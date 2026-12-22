"""Proxmox VE connection (REST API with an API token, read only).

Reads what the Home Assistant Proxmox VE integration does not offer: the
virtual network cards of each guest (their MAC addresses, so the router's
entries can be tied to the right VM), PCI devices passed through to a guest
(e.g. network cards given to a router VM) and the host's own interfaces.

Least privilege: an API token of a separate user with the built-in role
``PVEAuditor`` on ``/`` (only ``*.Audit`` rights: read, never change). With
privilege separation the token needs the same role itself. A token that can
do more is reported as a problem.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol

from .base import CONF_VERIFY_SSL, AdapterAuthError, AdapterError, normalize_mac
from .devices import (
    KIND_HYPERVISOR,
    DeviceAdapter,
    DeviceData,
    Guest,
    HostNic,
    Node,
    PciDevice,
)

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_TOKEN_ID = "token_id"
CONF_TOKEN_SECRET = "token_secret"

TIMEOUT = aiohttp.ClientTimeout(total=20)

_NET_KEY = re.compile(r"^net\d+$")
_PCI_KEY = re.compile(r"^hostpci\d+$")
_PCI_ID = re.compile(r"^(?:([0-9a-f]{4}):)?([0-9a-f]{2}:[0-9a-f]{2})(?:\.([0-7]))?$")


class _NotAvailable(Exception):
    """Endpoint does not exist or the token may not use it."""


def guest_macs(config: dict[str, Any]) -> list[str]:
    """MAC addresses of the virtual network cards in a VM or CT config."""
    macs: list[str] = []
    for key, value in config.items():
        if not _NET_KEY.match(key) or not isinstance(value, str):
            continue
        for part in value.split(","):
            _, _, val = part.partition("=")
            if (mac := normalize_mac(val)) and mac not in macs:
                macs.append(mac)
                break
    return macs


def guest_bridges(config: dict[str, Any]) -> list[str]:
    """Host bridges the virtual network cards of a VM or CT are attached to."""
    bridges: list[str] = []
    for key, value in config.items():
        if not _NET_KEY.match(key) or not isinstance(value, str):
            continue
        for part in value.split(","):
            name, _, val = part.partition("=")
            if name == "bridge" and val and val not in bridges:
                bridges.append(val)
    return bridges


def pci_ids(value: str) -> list[str]:
    """PCI ids in a hostpci option ("0000:01:00.0,pcie=1", "01:00", ...).

    An id without function ("01:00") means all functions of the device; it
    is returned as "0000:01:00" and matched as a prefix. Mappings are
    returned as "mapping=<name>".
    """
    first = value.split(",")[0]
    key, sep, val = first.partition("=")
    if sep:
        if key == "mapping":
            return [f"mapping={val}"]
        first = val
    ids: list[str] = []
    for item in first.split(";"):
        match = _PCI_ID.match(item.strip().lower())
        if match is None:
            continue
        domain, bus_dev, func = match.groups()
        pci = f"{domain or '0000'}:{bus_dev}"
        ids.append(f"{pci}.{func}" if func is not None else pci)
    return ids


def parse_pve_disks(rows: Any) -> list[dict[str, Any]]:
    """Disks of ``GET /nodes/<node>/disks/list``."""
    disks = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("devpath"):
            continue
        wearout = row.get("wearout")
        disks.append(
            {
                "device": str(row["devpath"]).rsplit("/", 1)[-1],
                "model": str(row.get("model") or "").strip() or None,
                "vendor": str(row.get("vendor") or "").strip() or None,
                "serial": str(row.get("serial") or "").strip() or None,
                "size": row.get("size") if isinstance(row.get("size"), int) else None,
                # PASSED / OK / FAILED / UNKNOWN
                "smart": str(row.get("health") or "").upper() or None,
                "wearout": wearout if isinstance(wearout, int) else None,
                "type": row.get("type") or None,
            }
        )
    return disks


class ProxmoxApiAdapter(DeviceAdapter):
    """Read nodes, guests, virtual NICs and PCI passthrough from Proxmox VE."""

    adapter_type: ClassVar[str] = "proxmox"
    name: ClassVar[str] = "Proxmox VE"
    kind: ClassVar[str] = KIND_HYPERVISOR

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """URL, token id and secret."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_TOKEN_ID, default=defaults.get(CONF_TOKEN_ID, "")
                ): str,
                vol.Required(
                    CONF_TOKEN_SECRET, default=defaults.get(CONF_TOKEN_SECRET, "")
                ): str,
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    @property
    def base_url(self) -> str:
        """The API base URL (port 8006 when none is given)."""
        url = str(self.config[CONF_URL]).rstrip("/")
        if "://" not in url:
            url = f"https://{url}"
        if url.count(":") < 2:
            url = f"{url}:8006"
        return f"{url}/api2/json"

    async def _get(self, path: str) -> Any:
        token = f"{self.config[CONF_TOKEN_ID]}={self.config[CONF_TOKEN_SECRET]}"
        try:
            async with self.session.get(
                self.base_url + path,
                headers={"Authorization": f"PVEAPIToken={token}"},
                timeout=TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    raise AdapterAuthError("Proxmox VE rejected the API token")
                if resp.status in (403, 404, 501):
                    raise _NotAvailable(f"{path}: HTTP {resp.status}")
                if resp.status != 200:
                    raise AdapterError(f"{path}: HTTP {resp.status}")
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(f"{path}: {err}") from err
        return body.get("data") if isinstance(body, dict) else None

    async def _get_or(self, path: str, default: Any) -> Any:
        try:
            data = await self._get(path)
        except _NotAvailable:
            _LOGGER.debug("Proxmox VE: %s not available with this token", path)
            return default
        return default if data is None else data

    async def async_get_data(self) -> DeviceData:
        """Read nodes, guests and their hardware."""
        try:
            version = await self._get("/version") or {}
        except _NotAvailable as err:
            raise AdapterAuthError("The token may not read the version") from err
        # Proxmox hides what a token may not see instead of refusing. With
        # privilege separation a token's rights are those of the token AND
        # its user, so both need the role; check what it really may do.
        perms = await self._get_or("/access/permissions", {})
        rights = {
            p
            for privs in (perms.values() if isinstance(perms, dict) else [])
            if isinstance(privs, dict)
            for p, on in privs.items()
            if on
        }
        if not {"VM.Audit", "Sys.Audit"} <= rights:
            raise AdapterAuthError(
                "The token may not read VMs (VM.Audit) and the host (Sys.Audit). "
                "With privilege separation both the token and its user need the "
                "role PVEAuditor on path / (Datacenter > Permissions > Add > "
                "User Permission and API Token Permission)"
            )
        nodes_raw = await self._get_or("/nodes", [])
        if not nodes_raw:
            raise AdapterAuthError("The token sees no Proxmox VE nodes")
        resources = await self._get_or("/cluster/resources?type=vm", [])
        nodes: list[Node] = []
        for row in nodes_raw:
            if not isinstance(row, dict) or not row.get("node"):
                continue
            node = Node(name=row["node"], online=row.get("status") == "online")
            if node.online:
                nics = await self._get_or(f"/nodes/{node.name}/network", [])
                node.nics = [
                    HostNic(
                        name=nic["iface"],
                        kind=nic.get("type") or "unknown",
                        address=nic.get("address"),
                        ports=str(
                            nic.get("bridge_ports") or nic.get("slaves") or ""
                        ).split(),
                        active=bool(nic["active"]) if "active" in nic else None,
                    )
                    for nic in nics
                    if isinstance(nic, dict) and nic.get("iface")
                ]
                # Package updates from the node's last "apt update" (Sys.Audit).
                node.updates = [
                    {
                        "package": str(pkg["Package"]),
                        "installed": str(pkg.get("OldVersion") or ""),
                        "latest": str(pkg.get("Version") or ""),
                    }
                    for pkg in await self._get_or(f"/nodes/{node.name}/apt/update", [])
                    if isinstance(pkg, dict) and pkg.get("Package")
                ]
                # Physical disks with SMART health and SSD wear (Sys.Audit).
                node.disks = parse_pve_disks(
                    await self._get_or(f"/nodes/{node.name}/disks/list", [])
                )
            nodes.append(node)

        guests: list[Guest] = []
        online = {n.name for n in nodes if n.online}
        configs: list[tuple[Guest, str]] = []
        for row in resources:
            if not isinstance(row, dict) or row.get("template"):
                continue
            kind = {"qemu": "vm", "lxc": "container"}.get(row.get("type", ""))
            if kind is None or row.get("vmid") is None or not row.get("node"):
                continue
            guest = Guest(
                guest_id=str(row["vmid"]),
                name=row.get("name") or f"{kind} {row['vmid']}",
                kind=kind,
                node=row["node"],
                running=row.get("status") == "running" if "status" in row else None,
                # "unknown" while the node is away.
                state=s if (s := row.get("status")) != "unknown" else None,
            )
            guests.append(guest)
            if guest.node in online:
                path = "qemu" if kind == "vm" else "lxc"
                configs.append(
                    (guest, f"/nodes/{guest.node}/{path}/{guest.guest_id}/config")
                )
        results = await asyncio.gather(*(self._get_or(path, {}) for _, path in configs))
        passthrough: dict[str, list[tuple[Guest, str]]] = {}
        for (guest, _), config in zip(configs, results, strict=True):
            guest.macs = guest_macs(config)
            guest.bridges = guest_bridges(config)
            for key, value in config.items():
                if _PCI_KEY.match(key) and isinstance(value, str):
                    for pci in pci_ids(value):
                        passthrough.setdefault(guest.node, []).append((guest, pci))
        if passthrough:
            await self._resolve_pci(passthrough)

        return DeviceData(
            kind=self.kind,
            name=nodes[0].name if len(nodes) == 1 else "Proxmox VE",
            host=self.host,
            manufacturer="Proxmox Server Solutions",
            model="Proxmox VE",
            firmware=version.get("version"),
            nodes=nodes,
            guests=guests,
            excess_privileges=await self._excess_privileges(),
        )

    async def _resolve_pci(
        self, passthrough: dict[str, list[tuple[Guest, str]]]
    ) -> None:
        """Look up class and name of passed-through PCI devices."""
        mappings: dict[tuple[str, str], list[str]] = {}
        if any(
            pci.startswith("mapping=") for v in passthrough.values() for _, pci in v
        ):
            for row in await self._get_or("/cluster/mapping/pci", []):
                for entry in row.get("map") or []:
                    fields = dict(
                        part.partition("=")[::2] for part in str(entry).split(",")
                    )
                    if fields.get("node") and fields.get("path"):
                        mappings.setdefault((row.get("id"), fields["node"]), []).extend(
                            pci_ids(fields["path"])
                        )
        for node, items in passthrough.items():
            devices = {
                str(row["id"]).lower(): row
                for row in await self._get_or(f"/nodes/{node}/hardware/pci", [])
                if isinstance(row, dict) and row.get("id")
            }
            for guest, pci in items:
                ids = (
                    mappings.get((pci.removeprefix("mapping="), node), [])
                    if pci.startswith("mapping=")
                    else [pci]
                )
                for pci_id in ids:
                    # "0000:01:00" (no function) = all its functions.
                    matches = sorted(
                        dev_id
                        for dev_id in devices
                        if dev_id == pci_id or dev_id.startswith(f"{pci_id}.")
                    ) or [pci_id if "." in pci_id else f"{pci_id}.0"]
                    for dev_id in matches:
                        row = devices.get(dev_id, {})
                        guest.passthrough.append(
                            PciDevice(
                                pci_id=dev_id,
                                class_code=row.get("class"),
                                vendor=row.get("vendor_name"),
                                device=row.get("device_name"),
                            )
                        )

    async def _excess_privileges(self) -> list[str]:
        """Rights of the token beyond reading (anything but *.Audit)."""
        try:
            perms = await self._get("/access/permissions")
        except AdapterError:
            return []  # cannot tell now
        except _NotAvailable:
            return []
        extra: set[str] = set()
        for privs in (perms or {}).values():
            if isinstance(privs, dict):
                extra.update(
                    p for p, on in privs.items() if on and not p.endswith(".Audit")
                )
        return sorted(extra)
