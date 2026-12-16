"""Certificate watch: TLS certificates of devices with a web interface.

Looks at every CI whose web address (configuration URL, also settable by
hand in the panel) starts with https://, plus the router and connections
HomeCMDB logs in on over https, connects once a day (and on
request), reads the certificate without trusting it and remembers when it
expires. Home devices mostly use self-signed certificates, so the chain is
not judged; only the expiry date and whether it is self-signed.

Only devices in the CMDB are contacted, never the internet. Nothing is
written to disk: results are rebuilt after a restart.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.x509.oid import NameOID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.ssl import get_default_no_verify_context

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SIGNAL_CERTS_UPDATED = f"{DOMAIN}_certs_updated"
CHECK_INTERVAL = timedelta(days=1)
START_DELAY = 120  # seconds after start, so Home Assistant is up first
TIMEOUT = 10
PARALLEL = 4


def https_target(url: str | None) -> tuple[str, int] | None:
    """(host, port) of an https:// URL, else None."""
    if not url or not url.lower().startswith("https://"):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port or 443
    except ValueError:
        return None
    return (parts.hostname, port) if parts.hostname else None


def describe_certificate(der: bytes) -> dict[str, Any]:
    """Expiry, names and issuer of a DER certificate."""
    cert = x509.load_der_x509_certificate(der)

    def common_name(name: x509.Name) -> str | None:
        attrs = name.get_attributes_for_oid(NameOID.COMMON_NAME)
        return str(attrs[0].value) if attrs else name.rfc4514_string() or None

    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        names = [str(v) for v in san.value.get_values_for_type(x509.DNSName)]
        names += [str(v) for v in san.value.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        names = []
    return {
        "subject": common_name(cert.subject),
        "issuer": common_name(cert.issuer),
        "self_signed": cert.issuer == cert.subject,
        "not_before": cert.not_valid_before_utc.isoformat(),
        "expires": cert.not_valid_after_utc.isoformat(),
        "names": names[:10],
    }


async def fetch_certificate(host: str, port: int) -> bytes:
    """Connect without verifying and return the peer certificate (DER)."""
    try:
        ipaddress.ip_address(host)
        server_hostname = None  # no SNI for IP addresses
    except ValueError:
        server_hostname = host
    async with asyncio.timeout(TIMEOUT):
        _reader, writer = await asyncio.open_connection(
            host,
            port,
            ssl=get_default_no_verify_context(),
            server_hostname=server_hostname,
        )
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, TimeoutError):
            pass
    if not der:
        raise ValueError("no certificate")
    return der


class CertChecker:
    """Checks the certificates once a day; results per CI id."""

    def __init__(self, hass: HomeAssistant, inventory: Any) -> None:
        """Initialise."""
        self.hass = hass
        self.inventory = inventory
        self.results: dict[str, dict[str, Any]] = {}
        self.last_run: str | None = None
        self.running = False
        self._unsubs: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        # Replaceable in tests.
        self.fetch = fetch_certificate

    @callback
    def async_setup(self) -> None:
        """Schedule the first check shortly after start, then daily."""
        self._unsubs.append(async_call_later(self.hass, START_DELAY, self._on_timer))
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_timer, CHECK_INTERVAL)
        )

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self.async_start()

    @callback
    def async_start(self) -> None:
        """Start a check in the background (once at a time)."""
        if self._task is None or self._task.done():
            self._task = self.hass.async_create_background_task(
                self.async_check(), f"{DOMAIN} certificate check"
            )

    @callback
    def async_shutdown(self) -> None:
        """Stop timers and a running check."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def targets(self) -> dict[str, tuple[str, int]]:
        """CI id -> (host, port) for every CI with an https web address.

        Besides the configuration URL of a CI, the https addresses HomeCMDB
        itself logs in on count too: the router and every connection
        (hypervisor, switch, DNS server, ...), on the CI they belong to.
        """
        cis = self.inventory.cis
        found: dict[str, tuple[str, int]] = {}
        for ci in cis.values():
            if ci.stale or ci.disabled:
                continue
            if (target := https_target(ci.configuration_url)) is not None:
                found[ci.ci_id] = target
        for ci_id, url in self._login_urls():
            ci = cis.get(ci_id) if ci_id else None
            if ci is None or ci.stale or ci.disabled or ci_id in found:
                continue
            if (target := https_target(url)) is not None:
                found[ci_id] = target
        return found

    def _login_urls(self) -> list[tuple[str | None, str]]:
        """(CI id, URL) of the router and the connections."""
        result: list[tuple[str | None, str]] = []
        inventory = self.inventory
        router = getattr(inventory, "router", None)
        if router is not None and (url := _adapter_url(router)):
            result.append((getattr(inventory, "router_ci_id", None), url))
        for coordinator in (getattr(inventory, "connections", None) or {}).values():
            adapter = getattr(coordinator, "adapter", None)
            url = _adapter_url(coordinator)
            if adapter is None or not url:
                continue
            host = adapter.host
            own = next(
                (
                    ci.ci_id
                    for ci in inventory.cis.values()
                    if ci.connection == adapter.adapter_type
                    and host
                    and (host in ci.ip_addresses or ci.hostname == host)
                ),
                None,
            )
            if own is None and hasattr(inventory, "_find_device_ci"):
                match = inventory._find_device_ci(host, None)
                own = match.ci_id if match else None
            result.append((own, url))
        return result

    async def async_check(self) -> None:
        """Check all targets now."""
        self.running = True
        targets = self.targets()
        limit = asyncio.Semaphore(PARALLEL)
        results: dict[str, dict[str, Any]] = {}

        async def one(ci_id: str, host: str, port: int) -> None:
            entry: dict[str, Any] = {
                "host": host,
                "port": port,
                "checked": dt_util.utcnow().isoformat(),
            }
            async with limit:
                try:
                    entry.update(describe_certificate(await self.fetch(host, port)))
                except (OSError, TimeoutError, ValueError) as err:
                    entry["error"] = str(err) or type(err).__name__
                    old = self.results.get(ci_id)
                    if (
                        old
                        and old.get("expires")
                        and (old["host"], old["port"])
                        == (
                            host,
                            port,
                        )
                    ):
                        # Keep the last known certificate of a device that
                        # is briefly unreachable (offline has its own rule).
                        entry.update({k: v for k, v in old.items() if k not in entry})
            results[ci_id] = entry

        try:
            await asyncio.gather(
                *(one(ci_id, host, port) for ci_id, (host, port) in targets.items())
            )
        finally:
            self.running = False
        self.results = results
        self.last_run = dt_util.utcnow().isoformat()
        _LOGGER.debug("Checked %d certificates", len(results))
        async_dispatcher_send(self.hass, SIGNAL_CERTS_UPDATED)

    def days_left(self, ci_id: str) -> int | None:
        """Whole days until the certificate of a CI expires (negative = expired)."""
        expires = (self.results.get(ci_id) or {}).get("expires")
        if not expires:
            return None
        delta = datetime.fromisoformat(expires) - dt_util.utcnow()
        return delta.days

    def as_dict(self) -> dict[str, Any]:
        """Status for the panel."""
        return {
            "last_run": self.last_run,
            "running": self.running,
            "certificates": {
                ci_id: {**r, "days_left": self.days_left(ci_id)}
                for ci_id, r in self.results.items()
            },
        }


def _adapter_url(coordinator: Any) -> str | None:
    """The URL an adapter logs in on (with its default port), if any."""
    adapter = getattr(coordinator, "adapter", None)
    if adapter is None:
        return None
    try:
        url = getattr(adapter, "base_url", None) or adapter.config.get("url")
    except (KeyError, AttributeError, TypeError):
        return None
    return str(url) if url else None
