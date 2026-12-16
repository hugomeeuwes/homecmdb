"""Docker hosts and their containers, read only.

Two ways in, one result (``KIND_CONTAINERS``):

* **Docker Engine API**: the API of one Docker host. Never expose the
  Docker socket itself (that is root on the host): put a read-only proxy in
  front of it, e.g. ``tecnativa/docker-socket-proxy`` with
  ``CONTAINERS=1 INFO=1`` and ``POST=0`` (the default), on port 2375.
* **Portainer**: an access token of a Portainer user. Portainer proxies the
  same Docker API for every environment (endpoint) it manages, so one
  connection covers all Docker hosts in Portainer.

Every container becomes a CI that runs on its Docker host's engine, which
runs on the machine with the host's address. Containers of one Compose
project (or Portainer stack) are part of one application CI.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, ClassVar
from urllib.parse import urlparse

import aiohttp
import voluptuous as vol

from .base import CONF_VERIFY_SSL, AdapterAuthError, AdapterError, normalize_mac
from .devices import (
    KIND_CONTAINERS,
    Container,
    DeviceAdapter,
    DeviceData,
    DockerHost,
)

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_API_KEY = "api_key"
TIMEOUT = aiohttp.ClientTimeout(total=20)

#: Compose / Portainer stack labels (first one present wins).
PROJECT_LABELS = ("com.docker.compose.project", "com.docker.stack.namespace")
VERSION_LABELS = ("org.opencontainers.image.version", "org.label-schema.version")
#: A container name nobody uses: probing it shows whether writes are allowed.
_PROBE = "homecmdb-write-probe-does-not-exist"


def split_image(image: str | None) -> tuple[str | None, str | None]:
    """ "ghcr.io/immich-app/immich-server:v1.2" -> (repository, tag)."""
    if not image or image.startswith("sha256:"):
        return None, None
    image = image.split("@", 1)[0]
    head, _, last = image.rpartition("/")
    if ":" in last:
        last, tag = last.split(":", 1)
    else:
        tag = None
    return (f"{head}/{last}" if head else last), tag


def parse_containers(rows: Any, host: str) -> list[Container]:
    """Containers of ``GET /containers/json?all=1``."""
    result: list[Container] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        names = [str(n).lstrip("/") for n in row.get("Names") or []]
        name = next((n for n in names if "/" not in n), None)
        if not name:
            continue
        labels = row.get("Labels") or {}
        image, tag = split_image(row.get("Image"))
        version = next((labels[k] for k in VERSION_LABELS if labels.get(k)), None)
        if tag and tag != "latest":
            version = version or tag
        ports = sorted(
            {
                int(p["PublicPort"])
                for p in row.get("Ports") or []
                if isinstance(p, dict) and p.get("PublicPort")
            }
        )
        macs: list[str] = []
        ips: list[str] = []
        networks = (row.get("NetworkSettings") or {}).get("Networks") or {}
        mode = (row.get("HostConfig") or {}).get("NetworkMode")
        for net in networks.values():
            if not isinstance(net, dict):
                continue
            if (ip := net.get("IPAddress")) and ip not in ips:
                ips.append(ip)
            if (mac := normalize_mac(net.get("MacAddress"))) and mac not in macs:
                macs.append(mac)
        state = row.get("State")
        result.append(
            Container(
                name=name,
                host=host,
                image=image,
                tag=tag,
                version=version,
                running=state == "running" if state else None,
                state=state,
                project=next(
                    (labels[k] for k in PROJECT_LABELS if labels.get(k)), None
                ),
                ports=ports,
                macs=macs,
                ips=ips,
                network_mode=mode,
                image_ref=row.get("Image") or None,
                image_id=row.get("ImageID") or None,
            )
        )
    return result


#: Engine "Architecture" (uname) -> OCI platform architecture[/variant].
_ARCHES = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "arm/v7",
    "armv6l": "arm/v6",
    "i686": "386",
    "i386": "386",
    "ppc64le": "ppc64le",
    "s390x": "s390x",
    "riscv64": "riscv64",
}


def engine_platform(info: dict[str, Any]) -> str | None:
    """ "linux/amd64" from the engine's /info."""
    arch = _ARCHES.get(str(info.get("Architecture") or "").lower())
    return f"{info.get('OSType') or 'linux'}/{arch}" if arch else None


def endpoint_address(url: str | None, fallback: str | None) -> str | None:
    """Machine address of a Portainer environment URL (socket = Portainer's)."""
    url = str(url or "").strip()
    if not url or url.startswith(("unix:", "npipe:")):
        return fallback
    try:
        return urlparse(url if "://" in url else f"tcp://{url}").hostname or fallback
    except ValueError:
        return fallback


class _DockerBase(DeviceAdapter):
    kind: ClassVar[str] = KIND_CONTAINERS
    #: Scheme when the address has none.
    default_scheme: ClassVar[str] = "http"

    @property
    def base_url(self) -> str:
        url = str(self.config[CONF_URL]).strip().rstrip("/")
        return url if "://" in url else f"{self.default_scheme}://{url}"

    def _headers(self) -> dict[str, str]:
        return {}

    async def _request(self, method: str, path: str, *, ok404: bool = False) -> Any:
        try:
            async with self.session.request(
                method,
                f"{self.base_url}{path}",
                headers=self._headers(),
                timeout=TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    raise AdapterAuthError(f"{self.name} rejected the login")
                if resp.status == 403:
                    raise _Forbidden(path)
                if resp.status == 404 and ok404:
                    return None
                if resp.status >= 400:
                    raise AdapterError(
                        f"{self.name}: {path} answered HTTP {resp.status}"
                    )
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(f"Cannot reach {self.name}: {err}") from err

    async def _can_write(self, prefix: str) -> bool:
        """Whether a harmless write (start a container that does not exist)
        gets past the API: a 404 means writes are allowed."""
        try:
            async with self.session.post(
                f"{self.base_url}{prefix}/containers/{_PROBE}/start",
                headers=self._headers(),
                timeout=TIMEOUT,
            ) as resp:
                return resp.status == 404
        except (aiohttp.ClientError, TimeoutError):
            return False


class _Forbidden(AdapterError):
    """The API (or its proxy) does not allow this path."""


class DockerAdapter(_DockerBase):
    """One Docker host through its Engine API (behind a read-only proxy)."""

    adapter_type: ClassVar[str] = "docker"
    name: ClassVar[str] = "Docker"

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address of the (proxied) Docker API."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    async def async_get_data(self) -> DeviceData:
        """Engine info and all containers."""
        try:
            info, version, rows = await asyncio.gather(
                self._request("GET", "/info"),
                self._request("GET", "/version"),
                self._request("GET", "/containers/json?all=1"),
            )
        except _Forbidden as err:
            raise AdapterAuthError(
                "The Docker API proxy does not allow reading containers and "
                "system info (set CONTAINERS=1 and INFO=1)"
            ) from err
        info = info or {}
        host = DockerHost(
            key="local",
            name=info.get("Name") or self.host or "Docker",
            address=self.host,
            engine_version=(version or {}).get("Version") or info.get("ServerVersion"),
            os=info.get("OperatingSystem"),
            online=True,
            platform=engine_platform(info),
        )
        excess = []
        if await self._can_write(""):
            excess.append("Docker API: write access (start/stop/create)")
        return DeviceData(
            kind=self.kind,
            name=host.name,
            host=self.host,
            manufacturer="Docker",
            model="Docker Engine",
            firmware=host.engine_version,
            docker_hosts=[host],
            containers=parse_containers(rows, host.key),
            excess_privileges=excess,
        )


class PortainerAdapter(_DockerBase):
    """All Docker environments of a Portainer server."""

    adapter_type: ClassVar[str] = "portainer"
    name: ClassVar[str] = "Portainer"
    default_scheme: ClassVar[str] = "https"

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address and access token."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(CONF_API_KEY, default=defaults.get(CONF_API_KEY, "")): str,
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": str(self.config.get(CONF_API_KEY) or "")}

    async def async_get_data(self) -> DeviceData:
        """Portainer version, its environments and their containers."""
        status = await self._request("GET", "/api/status", ok404=True) or {}
        try:
            endpoints = await self._request("GET", "/api/endpoints")
        except _Forbidden as err:
            raise AdapterAuthError("Portainer rejected the access token") from err
        hosts: list[DockerHost] = []
        containers: list[Container] = []
        excess: list[str] = []
        for ep in endpoints if isinstance(endpoints, list) else []:
            # Type 1 = Docker socket, 2 = agent, 4 = Edge agent (all Docker).
            if not isinstance(ep, dict) or ep.get("Type") not in (1, 2, 4):
                continue
            key = str(ep.get("Id"))
            prefix = f"/api/endpoints/{key}/docker"
            host = DockerHost(
                key=key,
                name=str(ep.get("Name") or key),
                address=endpoint_address(ep.get("URL"), self.host),
                online=ep.get("Status") == 1,
            )
            hosts.append(host)
            if host.online is False:
                continue
            try:
                info, rows = await asyncio.gather(
                    self._request("GET", f"{prefix}/info"),
                    self._request("GET", f"{prefix}/containers/json?all=1"),
                )
            except AdapterAuthError:
                raise
            except AdapterError as err:
                _LOGGER.debug("Portainer environment %s: %s", host.name, err)
                host.online = False
                continue
            info = info or {}
            host.name = info.get("Name") or host.name
            host.engine_version = info.get("ServerVersion")
            host.os = info.get("OperatingSystem")
            host.platform = engine_platform(info)
            containers.extend(parse_containers(rows, key))
        me = await self._request("GET", "/api/users/me", ok404=True)
        if isinstance(me, dict) and me.get("Role") == 1:
            excess.append("Portainer: administrator account")
        return DeviceData(
            kind=self.kind,
            name="Portainer",
            host=self.host,
            manufacturer="Portainer",
            model="Portainer",
            firmware=status.get("Version"),
            docker_hosts=hosts,
            containers=containers,
            excess_privileges=excess,
        )
