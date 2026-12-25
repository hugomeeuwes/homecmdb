"""Port scan: button for little-known items, and by itself only when asked."""

import asyncio
import errno
from datetime import timedelta
from types import SimpleNamespace

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.config_flow import _OPT_IN_TOGGLES
from custom_components.homecmdb.const import (
    CI_CLASSES,
    CONF_PORT_SCAN_ENABLED,
    DOMAIN,
)
from custom_components.homecmdb.port_scan import (
    ABSENT,
    ANSWERED,
    PORTS,
    RULES,
    SILENT,
    little_known,
    recognise,
    scan_address,
)

from .test_problems import _snapshot
from .test_wishes import _setup

MAC = "00:11:22:00:00:01"
OTHER = "00:11:22:00:00:02"


class FakeScan:
    """Answers per address; remembers what was scanned."""

    def __init__(self, open_ports: list[int], state: str = ANSWERED) -> None:
        self.answer = (open_ports, state)
        self.asked: list[str] = []

    async def __call__(self, ip: str) -> tuple[list[int], str]:
        self.asked.append(ip)
        return self.answer


async def _start(hass: HomeAssistant, scan: FakeScan, *clients, **options):
    manager = (await _setup(hass, options)).runtime_data
    manager.port_scanner.scan = scan
    manager.port_scanner.pause = 0
    manager.async_set_network(_snapshot(*clients))
    return manager


def _client(mac=MAC, ip="192.168.1.61", **kwargs) -> NetworkClient:
    return NetworkClient(mac=mac, ips=[ip], **{"online": True, **kwargs})


def _by_mac(manager, mac=MAC):
    return next(
        c for c in manager.cis.values() if any(i.address == mac for i in c.interfaces)
    )


@pytest.mark.parametrize(
    ("ports", "kind", "certainty"),
    [
        ([80, 443, 631, 9100], "printer", "likely"),
        ([9100], "printer", "possible"),
        ([8008, 8009, 8443], "cast", "likely"),
        ([62078], "apple_mobile", "likely"),
        ([22, 111, 8006], "proxmox", "likely"),
        ([80, 554], "camera", "likely"),
        ([554], "camera", "possible"),
        ([135, 139, 445], "windows", "likely"),
        ([22, 445, 2049], "nas", "likely"),
        ([22], "linux", "possible"),
    ],
)
def test_recognise(ports, kind, certainty) -> None:
    """Telling ports win; one common port is a weak hint."""
    guess = recognise(ports)
    assert (guess["kind"], guess["certainty"]) == (kind, certainty)
    assert set(guess["ports"]) <= set(ports)


def test_rules_are_sound() -> None:
    """Web pages alone say nothing; rules only use ports that are scanned."""
    assert recognise([]) is None
    assert recognise([80, 443, 8080]) is None
    for rule in RULES:
        assert {*rule.every, *rule.some} <= set(PORTS)
        assert rule.every or rule.some
        assert rule.ci_class in CI_CLASSES


async def test_scan_address(socket_enabled, monkeypatch) -> None:
    """A real connection: open and refused are told apart, nothing is sent."""
    received = []

    async def serve(reader, writer):
        received.append(await reader.read())
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(
        "custom_components.homecmdb.port_scan.PORTS", {port: "x", 1: "closed"}
    )
    monkeypatch.setattr("custom_components.homecmdb.port_scan.FIRST_PORT", 1)
    assert await scan_address("127.0.0.1") == ([port], ANSWERED)
    await asyncio.sleep(0.05)
    assert received == [b""]
    server.close()


async def test_scan_address_silent(monkeypatch) -> None:
    """No answer on any port is not the same as closed ports."""

    async def silent(ip, port):
        raise TimeoutError

    monkeypatch.setattr(asyncio, "open_connection", silent)
    assert await scan_address("192.168.1.9") == ([], SILENT)


async def test_scan_address_absent(monkeypatch) -> None:
    """Nobody has the address: no scan. A quick refusal is a firewall."""
    tried = []

    async def unreachable(ip, port):
        tried.append(port)
        raise OSError(errno.EHOSTUNREACH, "No route to host")

    monkeypatch.setattr(asyncio, "open_connection", unreachable)
    assert await scan_address("192.168.1.9") == ([], SILENT)
    assert len(tried) == len(PORTS)
    tried.clear()
    monkeypatch.setattr("custom_components.homecmdb.port_scan.ABSENT_AFTER", 0)
    assert await scan_address("192.168.1.9") == ([], ABSENT)
    assert len(tried) == 1


async def test_scans_the_address_in_use(hass: HomeAssistant) -> None:
    """Old leases and addresses of other devices are left alone."""
    scan = FakeScan([], SILENT)
    manager = await _start(
        hass,
        scan,
        NetworkClient(
            mac=MAC,
            ips=["192.168.1.11", "192.168.1.20", "192.168.1.147"],
            active_ips=["192.168.1.11", "192.168.1.147"],
            online=True,
        ),
        NetworkClient(
            mac=OTHER, ips=["192.168.1.11"], active_ips=["192.168.1.11"], online=True
        ),
    )
    ci_id = _by_mac(manager).ci_id
    result = await manager.port_scanner.async_scan(ci_id)
    assert scan.asked == ["192.168.1.147"]
    assert (result["state"], result["online"]) == (SILENT, True)
    # Shared according to the router: the access point knows whose it is.
    manager.wifi = SimpleNamespace(
        clients={MAC: SimpleNamespace(ip="192.168.1.11", online=True)}
    )
    ci = manager.cis[ci_id]
    assert manager.port_scanner.addresses(ci) == ["192.168.1.11", "192.168.1.147"]
    assert manager.port_scanner.addresses(_by_mac(manager, OTHER)) == []


async def test_second_address_when_the_first_is_silent(hass: HomeAssistant) -> None:
    """A device with two addresses is tried on both."""
    manager = await _start(
        hass,
        FakeScan([]),
        NetworkClient(mac=MAC, ips=["192.168.1.4", "192.168.1.5"], online=True),
    )

    async def scan(ip):
        return ([22], ANSWERED) if ip.endswith(".5") else ([], SILENT)

    manager.port_scanner.scan = scan
    result = await manager.port_scanner.async_scan(_by_mac(manager).ci_id)
    assert result["address"] == "192.168.1.5"
    assert result["guess"]["kind"] == "linux"


async def test_result_of_the_first_version(hass: HomeAssistant) -> None:
    """Scans stored by 0.79.0 still show."""
    manager = await _start(hass, FakeScan([]), _client())
    ci = _by_mac(manager)
    manager.port_scanner.results[ci.ci_id] = {
        "at": "2026-12-25T09:53:40+00:00",
        "address": "192.168.1.61",
        "open": [],
        "reachable": False,
        "dismissed": [],
    }
    shown = manager.port_scanner.describe(ci)
    assert (shown["state"], shown["online"]) == (SILENT, None)


async def test_button_suggests_and_user_decides(
    hass: HomeAssistant, hass_ws_client
) -> None:
    """The button works with the module off; the class waits for the user."""
    scan = FakeScan([631, 9100])
    manager = await _start(hass, scan, _client())
    ci = _by_mac(manager)
    assert ci.port_scannable
    assert ci.port_scan == {}
    before = ci.ci_class

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/port_scan", "ci_id": ci.ci_id})
    result = (await client.receive_json())["result"]
    assert result["guess"]["kind"] == "printer"
    assert scan.asked == ["192.168.1.61"]
    ci = _by_mac(manager)
    assert ci.ci_class == before  # only a suggestion
    assert ci.port_scan["suggest"]
    assert [o["port"] for o in ci.port_scan["open"]] == [631, 9100]

    # Accepting it makes the class the user's own; nothing left to suggest.
    manager.async_set_overrides(ci.ci_id, {"ci_class": "hardware"})
    ci = _by_mac(manager)
    assert ci.ci_class == "hardware"
    assert not ci.port_scan["suggest"]
    assert not ci.port_scannable


async def test_dismiss(hass: HomeAssistant, hass_ws_client) -> None:
    """A suggestion that was turned down stays away, also after a new scan."""
    manager = await _start(hass, FakeScan([631, 9100]), _client())
    ci_id = _by_mac(manager).ci_id
    client = await hass_ws_client(hass)
    for kind in ("port_scan", "port_scan/dismiss", "port_scan"):
        await client.send_json_auto_id({"type": f"homecmdb/{kind}", "ci_id": ci_id})
        assert (await client.receive_json())["success"]
    assert manager.cis[ci_id].port_scan["guess"]["kind"] == "printer"
    assert not manager.cis[ci_id].port_scan["suggest"]
    # Something else is a new suggestion.
    manager.port_scanner.scan = FakeScan([8008, 8009])
    await manager.port_scanner.async_scan(ci_id)
    manager.async_rebuild()
    assert manager.cis[ci_id].port_scan["suggest"]


async def test_only_the_home_network(hass: HomeAssistant, hass_ws_client) -> None:
    """No internet, no provider equipment, no address of another device."""
    scan = FakeScan([22])
    manager = await _start(
        hass,
        scan,
        _client(ip="8.8.8.8"),
        _client(OTHER, "10.225.0.1", upstream=True),
        _client("00:11:22:00:00:03", "192.168.1.7", online=False),
        _client("00:11:22:00:00:04", "192.168.1.7"),
    )
    client = await hass_ws_client(hass)
    for mac in (MAC, OTHER, "00:11:22:00:00:03"):
        ci = _by_mac(manager, mac)
        assert not ci.port_scannable
        await client.send_json_auto_id(
            {"type": "homecmdb/port_scan", "ci_id": ci.ci_id}
        )
        assert (await client.receive_json())["error"]["code"] == "not_possible"
    assert scan.asked == []
    assert _by_mac(manager, "00:11:22:00:00:04").port_scannable


async def test_known_items_have_no_button(hass: HomeAssistant) -> None:
    """A clear host name that tells the class needs no scan."""
    manager = await _start(hass, FakeScan([]), _client(hostname="Kitchen-iPad"))
    assert not little_known(_by_mac(manager))


async def test_readable_name_made_from_a_code(hass: HomeAssistant) -> None:
    """A name that HomeCMDB made up around a serial number still says little."""
    manager = await _start(
        hass, FakeScan([]), _client(hostname="23HW018304", vendor="Synology")
    )
    ci = _by_mac(manager)
    assert ci.port_scannable
    ci.class_reason = None  # leaves only the name to go by
    assert little_known(ci)


async def test_automatic_is_off_by_default(hass: HomeAssistant) -> None:
    """Without the option nothing is ever scheduled."""
    assert CONF_PORT_SCAN_ENABLED in _OPT_IN_TOGGLES
    manager = await _start(hass, FakeScan([]), _client())
    assert not manager.port_scanner.automatic
    assert manager.port_scanner._unsubs == []


async def test_automatic_scan(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_storage
) -> None:
    """Little-known online items, once a week; sooner when nothing answered."""
    scan = FakeScan([8008, 8009])
    clients = (
        _client(),
        _client(OTHER, "192.168.1.62", hostname="Kitchen-iPad"),
        _client("00:11:22:00:00:03", "192.168.1.63", online=False),
    )
    manager = await _start(hass, scan, *clients, **{CONF_PORT_SCAN_ENABLED: True})
    scanner = manager.port_scanner
    assert len(scanner._unsubs) == 2
    await scanner.async_scan_due()
    await scanner.async_scan_due()
    assert scan.asked == ["192.168.1.61"]

    freezer.move_to(dt_util.utcnow() + timedelta(days=7, minutes=1))
    scanner.scan = silent = FakeScan([], SILENT)
    await scanner.async_scan_due()
    freezer.move_to(dt_util.utcnow() + timedelta(days=1, minutes=1))
    await scanner.async_scan_due()
    assert silent.asked == ["192.168.1.61"] * 2

    # Kept over a restart.
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    ci_id = _by_mac(manager).ci_id
    stored = hass_storage[f"{DOMAIN}.port_scan"]["data"]["results"]
    assert stored[ci_id]["state"] == SILENT


def test_panel_has_a_text_for_every_kind() -> None:
    """Every kind is named in English and Dutch."""
    from custom_components.homecmdb.panel import FRONTEND_DIR

    source = (FRONTEND_DIR / "homecmdb-panel.js").read_text(encoding="utf-8")
    for kind in {rule.kind for rule in RULES}:
        assert source.count(f"    ps_kind_{kind}: ") == 2, kind
