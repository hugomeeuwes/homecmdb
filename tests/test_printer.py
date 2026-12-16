"""Tests for the network printer connection (SNMP Printer-MIB)."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.adapters.snmp_printer import SnmpPrinterAdapter
from custom_components.homecmdb.const import DOMAIN

from .test_snmp import FakeClient

PRINTER = {"id": "pr1", "adapter": "snmp_printer", "url": "192.168.1.40"}
SUPPLY = "1.3.6.1.2.1.43.11.1.1"


def _values() -> dict[str, object]:
    values: dict[str, object] = {
        "1.3.6.1.2.1.1.5.0": b"BRN3C2AF4",
        "1.3.6.1.2.1.1.2.0": "1.3.6.1.4.1.2435.2.3.9.1",
        "1.3.6.1.2.1.25.3.2.1.3.1": b"Brother HL-L2350DW series",
        "1.3.6.1.2.1.25.3.5.1.1.1": 3,
        "1.3.6.1.2.1.43.5.1.1.17.1": b"E78123A9N123456",
        "1.3.6.1.2.1.43.10.2.1.4.1.1": 4321,
        "1.3.6.1.2.1.2.2.1.6.1": b"",
        "1.3.6.1.2.1.2.2.1.6.2": bytes.fromhex("3c2af4000040"),
    }
    for i, (kind, name, maximum, level) in enumerate(
        [
            (3, b"Black Toner", 100, 8),
            (9, b"Drum Unit", 12000, 9000),
            (4, b"Waste", -2, -3),
        ],
        start=1,
    ):
        values[f"{SUPPLY}.5.1.{i}"] = kind
        values[f"{SUPPLY}.6.1.{i}"] = name
        values[f"{SUPPLY}.8.1.{i}"] = maximum
        values[f"{SUPPLY}.9.1.{i}"] = level
    return values


async def test_printer_adapter() -> None:
    """Model, serial number, counter, status and supplies in percent."""
    adapter = SnmpPrinterAdapter(None, {"url": "192.168.1.40", "community": "public"})
    adapter.client = lambda: FakeClient(_values())
    data = await adapter.async_get_data()
    assert data.manufacturer == "Brother" and data.model == "HL-L2350DW series"
    assert data.serial_number == "E78123A9N123456"
    assert data.mac == "3c:2a:f4:00:00:40"
    assert data.page_count == 4321 and data.printer_status == "idle"
    assert data.supplies == [
        {"name": "Black Toner", "kind": "toner", "level": 8, "some_left": False},
        {"name": "Drum Unit", "kind": "opc", "level": 75, "some_left": False},
        {"name": "Waste", "kind": "waste_toner", "level": None, "some_left": True},
    ]


async def test_printer_ci_and_low_toner(hass: HomeAssistant, monkeypatch) -> None:
    """The printer CI gets the data; low toner becomes a problem."""
    monkeypatch.setattr(
        SnmpPrinterAdapter, "client", lambda self: FakeClient(_values())
    )
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [PRINTER]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    ci = next(c for c in inv.cis.values() if c.connection == "snmp_printer")
    assert ci.ci_class == "hardware" and ci.serial_number == "E78123A9N123456"
    assert ci.page_count == 4321 and ci.supplies[0]["level"] == 8
    inv.problems.async_evaluate()
    problem = next(p for p in inv.problems.problems.values() if p.rule == "supply_low")
    assert problem.severity == "warning" and problem.details["name"] == "Black Toner 8%"
