"""Certificate watch: TLS certificates of devices with a web interface.

Looks at every CI whose web address (configuration URL, also settable by
hand in the panel) starts with https://, plus the router and connections
HomeCMDB logs in on over https and Home Assistant's own certificate (its
certificate file, or its external https URL), connects once a day (and on
request), reads the certificate without trusting it and remembers when it
expires. Home devices mostly use self-signed certificates, so the chain is
not judged; only the expiry date, whether it is self-signed and whether a
private CA (such as Proxmox's own cluster CA) issued it rather than a public
one. One address is checked once: devices that only link to another
device's web interface (a hypervisor's VMs and storages) do not get its
certificate too.

Only devices in the CMDB are contacted, never the internet: a web address
an integration gives that points to the internet (a cloud device's app or
portal, such as a smoke detector's or a thermostat's) has a certificate the
manufacturer manages, so it is noted as such and not checked or reported.
An address entered by hand is always checked. Nothing is written to disk:
results are rebuilt after a restart.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import ipaddress
import logging
import re
import ssl
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.x509.oid import NameOID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.ssl import get_default_no_verify_context

from .const import DOMAIN, SOURCE_MANUAL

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


# Host name endings that only exist on a home network.
LOCAL_SUFFIXES = (
    ".local",
    ".lan",
    ".home",
    ".home.arpa",
    ".internal",
    ".localdomain",
    ".intranet",
    ".private",
    ".box",
)


def local_host(host: str) -> bool | None:
    """True: on the home network; False: on the internet; None: ask DNS."""
    host = host.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return not ip.is_global
    if "." not in host or host.endswith(LOCAL_SUFFIXES):
        return True
    return None


def _der_value(data: bytes, pos: int) -> tuple[int, int]:
    """(start, end) of the value of the DER element at ``pos``."""
    length = data[pos + 1]
    start = pos + 2
    if length & 0x80:
        size = length & 0x7F
        length = int.from_bytes(data[start : start + size], "big")
        start += size
    if start + length > len(data):
        raise ValueError("incomplete certificate")
    return start, start + length


def _with_positive_serial(der: bytes) -> bytes:
    """The certificate with a serial number of zero or less made positive.

    Some devices make such certificates. RFC 5280 disallows them, so
    cryptography warns at every load and will refuse them in a later version.
    HomeCMDB does not use the serial number, so only a copy for reading gets
    another one of the same length. Its signature no longer matches, which
    only matters for a certificate that has different names as issuer and
    subject while its own key signed it: that is not seen as self-signed.
    """
    try:
        pos = _der_value(der, 0)[0]  # Certificate
        pos = _der_value(der, pos)[0]  # TBSCertificate
        if der[pos] == 0xA0:  # the optional version
            pos = _der_value(der, pos)[1]
        if der[pos] != 0x02:  # INTEGER
            return der
        start, end = _der_value(der, pos)
    except (IndexError, ValueError):
        return der  # not a certificate: loading it tells what is wrong
    if int.from_bytes(der[start:end], "big", signed=True) > 0 or start == end:
        return der
    return der[:start] + b"\x01" + der[start + 1 :]


def _load_certificate(der: bytes) -> x509.Certificate:
    """Read a DER certificate, also one with an invalid serial number."""
    return x509.load_der_x509_certificate(_with_positive_serial(der))


def _pem_to_der(data: bytes) -> list[bytes]:
    """The certificates in a PEM file as DER, in the order of the file."""
    return [
        ssl.PEM_cert_to_DER_cert(block.decode("ascii"))
        for block in re.findall(
            rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----",
            data,
            re.DOTALL,
        )
    ]


def _is_self_signed(cert: x509.Certificate) -> bool:
    """Issued by itself: same name as issuer and subject, or signed by its key.

    Names are compared as encoded bytes and as text, because some devices
    write the same name with other string types in the two fields.
    """
    try:
        if cert.issuer.public_bytes() == cert.subject.public_bytes():
            return True
    except (ValueError, TypeError):
        pass
    if cert.issuer.rfc4514_string() == cert.subject.rfc4514_string():
        return True
    try:
        cert.verify_directly_issued_by(cert)
    except (ValueError, TypeError, InvalidSignature, AttributeError):
        return False
    return True


@functools.cache
def public_ca_names() -> frozenset[str]:
    """Subjects of the public CAs the system trusts (blocking: file read)."""
    try:
        import certifi

        with open(certifi.where(), "rb") as file:
            ders = _pem_to_der(file.read())
    except (ImportError, OSError, ValueError):
        return frozenset()
    names = set()
    for der in ders:
        try:
            names.add(_load_certificate(der).subject.rfc4514_string())
        except ValueError:
            continue  # one unreadable root does not hide the others
    return frozenset(names)


def _private_ca(
    cert: x509.Certificate, chain: list[bytes], public_cas: frozenset[str]
) -> bool | None:
    """Whether a CA of the owner's own (not a public one) issued ``cert``.

    Public CAs sign with intermediates (Let's Encrypt's change now and
    then), so the chain the server sent is followed: if any certificate in
    it is issued by, or is, a trusted root, it is public. Without a usable
    chain, a certificate with the marks of a public CA (Certificate
    Transparency timestamps, issuer or revocation addresses) is not called
    private either; None means unsure.
    """
    certs = [cert]
    for der in chain:
        try:
            certs.append(_load_certificate(der))
        except ValueError:
            continue
    for item in certs:
        if (
            item.issuer.rfc4514_string() in public_cas
            or item.subject.rfc4514_string() in public_cas
        ):
            return False
    # Signs of a public CA: logged in Certificate Transparency (needed for
    # browsers to trust it), or where to find the issuer or revocations.
    public_signs = (
        x509.PrecertificateSignedCertificateTimestamps,
        x509.AuthorityInformationAccess,
        x509.CRLDistributionPoints,
    )
    for ext in cert.extensions:
        if isinstance(ext.value, public_signs):
            return None
    return True


def describe_certificate(
    der: bytes | list[bytes], public_cas: frozenset[str] | None = None
) -> dict[str, Any]:
    """Expiry, names and issuer of a DER certificate (or chain, leaf first).

    With ``public_cas`` (see public_ca_names), ``private_ca`` tells that a
    CA outside that list issued it: the device's or the owner's own CA.
    """
    chain = list(der) if isinstance(der, list) else [der]
    der = chain[0]
    cert = _load_certificate(der)

    def common_name(name: x509.Name) -> str | None:
        attrs = name.get_attributes_for_oid(NameOID.COMMON_NAME)
        return str(attrs[0].value) if attrs else name.rfc4514_string() or None

    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        names = [str(v) for v in san.value.get_values_for_type(x509.DNSName)]
        names += [str(v) for v in san.value.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        names = []
    self_signed = _is_self_signed(cert)
    result: dict[str, Any] = {
        "subject": common_name(cert.subject),
        "issuer": common_name(cert.issuer),
        "self_signed": self_signed,
        "not_before": cert.not_valid_before_utc.isoformat(),
        "expires": cert.not_valid_after_utc.isoformat(),
        "names": names[:10],
        "fingerprint": hashlib.sha256(der).hexdigest(),
    }
    if public_cas and not self_signed:
        private = _private_ca(cert, chain[1:], public_cas)
        if private is not None:
            result["private_ca"] = private
    return result


def read_certificate_file(path: str) -> list[bytes]:
    """The certificates (DER) of a PEM file such as fullchain.pem, leaf first."""
    with open(path, "rb") as file:
        data = file.read()
    try:
        certs = _pem_to_der(data)
    except ValueError as err:
        raise ValueError(f"no certificate in {path}") from err
    if not certs:
        raise ValueError(f"no certificate in {path}")
    return certs


async def fetch_certificate(host: str, port: int) -> list[bytes]:
    """Connect without verifying; the chain the peer sent (DER), leaf first."""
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
        ssl_object = writer.get_extra_info("ssl_object")
        der = ssl_object.getpeercert(binary_form=True)
        chain: list[bytes] = []
        get_chain = getattr(ssl_object, "get_unverified_chain", None)  # 3.13+
        if get_chain is not None:
            try:
                chain = [bytes(c) for c in get_chain() or []]
            except (ValueError, TypeError):
                chain = []
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, TimeoutError):
            pass
    if not der:
        raise ValueError("no certificate")
    return [der, *(c for c in chain if c != der)]


class CertChecker:
    """Checks the certificates once a day; results per CI id."""

    def __init__(self, hass: HomeAssistant, inventory: Any) -> None:
        """Initialise."""
        self.hass = hass
        self.inventory = inventory
        self._maybe_cloud: set[str] = set()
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
        # Web addresses from an integration that may point to the internet.
        self._maybe_cloud = set()
        known_hosts = {
            h.lower() for c in cis.values() if (h := getattr(c, "hostname", None))
        }
        for ci in cis.values():
            if ci.stale or ci.disabled:
                continue
            if (target := https_target(ci.configuration_url)) is not None:
                found[ci.ci_id] = target
                if (
                    getattr(ci, "sources", {}).get("configuration_url") != SOURCE_MANUAL
                    and not local_host(target[0])
                    and target[0].lower() not in known_hosts
                ):
                    self._maybe_cloud.add(ci.ci_id)
        if (own := self.own_target()) is not None:
            ci_id, target, _path = own
            ci = cis.get(ci_id)
            if ci is not None and not ci.disabled:
                if ci_id in self._maybe_cloud:
                    self._maybe_cloud.discard(ci_id)
                    found[ci_id] = target
                found.setdefault(ci_id, target)
        for ci_id, url in self._login_urls():
            ci = cis.get(ci_id) if ci_id else None
            if ci is None or ci.stale or ci.disabled:
                continue
            if ci_id in found and ci_id not in self._maybe_cloud:
                continue
            if (target := https_target(url)) is not None:
                found[ci_id] = target
                self._maybe_cloud.discard(ci_id)
        return self._one_per_address(found)

    def _one_per_address(
        self, found: dict[str, tuple[str, int]]
    ) -> dict[str, tuple[str, int]]:
        """Keep one CI per host:port: the one the address belongs to.

        Integrations often give every device of a system the web address of
        the system itself (a hypervisor's VMs, storages and network cards),
        so its certificate would be listed once per child. Kept is the CI
        with that IP or host name, else the one the others hang from, else
        the oldest.
        """
        by_target: dict[tuple[str, int], list[str]] = {}
        for ci_id, target in found.items():
            by_target.setdefault((target[0].lower(), target[1]), []).append(ci_id)
        cis = self.inventory.cis
        parents: dict[str, set[str]] = {}
        for rel in getattr(self.inventory, "relationships", None) or []:
            parents.setdefault(rel.from_ci, set()).add(rel.to_ci)
        result: dict[str, tuple[str, int]] = {}
        for (host, _port), ci_ids in by_target.items():
            if len(ci_ids) > 1:
                owners = [
                    c
                    for c in ci_ids
                    if (ci := cis.get(c)) is not None
                    and (
                        host in getattr(ci, "ip_addresses", [])
                        or (getattr(ci, "hostname", None) or "").lower() == host
                    )
                ]
                group = set(ci_ids)
                roots = [c for c in ci_ids if not (parents.get(c, set()) & group)]
                pool = owners or roots or ci_ids
                ci_ids = [
                    min(
                        pool,
                        key=lambda c: (getattr(cis.get(c), "first_seen", "") or "", c),
                    )
                ]
            result[ci_ids[0]] = found[ci_ids[0]]
        return result

    def own_target(self) -> tuple[str, tuple[str, int], str | None] | None:
        """(CI id, (host, port), certificate file) of Home Assistant itself.

        Home Assistant's own certificate (for access from the internet,
        e.g. Let's Encrypt via DuckDNS) belongs on its own CI: the
        Supervisor's "Home Assistant Core" device, else the machine with
        Home Assistant's local address. When Home Assistant serves https
        itself, the certificate file is read directly (no connection to
        the outside address needed); otherwise the external https URL is
        contacted, which needs the router to allow reaching it from inside.
        """
        hass = getattr(self, "hass", None)
        if hass is None:
            return None
        path = getattr(getattr(hass, "http", None), "ssl_certificate", None)
        external = https_target(hass.config.external_url)
        if external is not None:
            host, port = external
        elif path:
            api = getattr(hass.config, "api", None)
            host, port = "localhost", getattr(api, "port", None) or 8123
        else:
            return None
        ci_id = self._own_ci_id()
        return (ci_id, (host, port), path or None) if ci_id else None

    def _own_ci_id(self) -> str | None:
        """The CI of Home Assistant itself, if it can be found."""
        cis = self.inventory.cis
        own_ids = {
            device.id
            for device in dr.async_get(self.hass).async_get_devices(
                identifiers={("hassio", "core")}
            )
        }
        for ci in cis.values():
            if own_ids.intersection(
                [ci.ha_device_id, *(getattr(ci, "ha_device_ids", None) or [])]
            ):
                return ci.ci_id
        api = getattr(self.hass.config, "api", None)
        local_ip = getattr(api, "local_ip", None)
        if local_ip and local_ip not in ("0.0.0.0", "127.0.0.1"):
            for ci in cis.values():
                if local_ip in ci.ip_addresses and not ci.stale:
                    return ci.ci_id
        return None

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

    async def async_check(self, only: str | None = None) -> None:
        """Check all targets now, or only the one of CI ``only``."""
        self.running = True
        targets = self.targets()
        if only is not None:
            targets = {k: v for k, v in targets.items() if k == only}
        own = self.own_target()
        files = {own[0]: own[2]} if own and own[2] and own[0] in targets else {}
        limit = asyncio.Semaphore(PARALLEL)
        results: dict[str, dict[str, Any]] = {}
        public_cas = await self.hass.async_add_executor_job(public_ca_names)

        maybe_cloud = set(self._maybe_cloud)
        wan_ips = {
            ip
            for ci in self.inventory.cis.values()
            if (ip := (getattr(ci, "wan", None) or {}).get("ipv4"))
        }

        async def one(ci_id: str, host: str, port: int) -> None:
            entry: dict[str, Any] = {
                "host": host,
                "port": port,
                "checked": dt_util.utcnow().isoformat(),
            }
            async with limit:
                if ci_id in maybe_cloud and await self._on_internet(
                    host, port, wan_ips
                ):
                    # The manufacturer's cloud: not ours to renew.
                    entry["managed"] = "cloud"
                    results[ci_id] = entry
                    return
                try:
                    if path := files.get(ci_id):
                        entry["file"] = path
                        der = await self.hass.async_add_executor_job(
                            read_certificate_file, path
                        )
                    else:
                        der = await self.fetch(host, port)
                    entry.update(describe_certificate(der, public_cas))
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
        if only is not None:
            self.results = {
                **{k: v for k, v in self.results.items() if k != only},
                **results,
            }
            async_dispatcher_send(self.hass, SIGNAL_CERTS_UPDATED)
            return
        self.results = results
        self.last_run = dt_util.utcnow().isoformat()
        _LOGGER.debug("Checked %d certificates", len(results))
        async_dispatcher_send(self.hass, SIGNAL_CERTS_UPDATED)

    async def _on_internet(self, host: str, port: int, wan_ips: set[str]) -> bool:
        """The host name points to the internet (not to us: a WAN address).

        Unknown names count as internet too: there is nothing at home to check.
        """
        if (local := local_host(host)) is not None:
            return not local
        try:
            infos = await asyncio.wait_for(
                self.hass.loop.getaddrinfo(host, port), TIMEOUT
            )
        except (OSError, TimeoutError):
            return True
        addresses = {info[4][0] for info in infos}
        if addresses & wan_ips:
            return False
        return all(local_host(a) is False for a in addresses)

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
