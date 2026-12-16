"""Network printer connection over SNMP (v2c or v3), read only.

Almost every network printer answers the standard Printer-MIB (RFC 3805)
and HOST-RESOURCES-MIB, whatever the make:

* ``prtMarkerSupplies``: toner, ink, drums, waste toner, ... with their
  level (as a share of the maximum capacity);
* ``prtMarkerLifeCount``: the page counter;
* ``prtGeneralSerialNumber``, ``hrDeviceDescr``: serial number and model;
* ``hrPrinterStatus``: idle, printing, warming up.

Same login settings as the SNMP switch connection.
"""

from __future__ import annotations

from typing import Any, ClassVar

from .devices import KIND_PRINTER, DeviceData
from .snmp_switch import (
    SYS_NAME,
    SYS_OBJECT_ID,
    SnmpSwitchAdapter,
    _mac_bytes,
    _text,
)

HR_DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3"
HR_PRINTER_STATUS = "1.3.6.1.2.1.25.3.5.1.1"
IF_PHYS_ADDRESS = "1.3.6.1.2.1.2.2.1.6"
PRT_SERIAL = "1.3.6.1.2.1.43.5.1.1.17"
PRT_LIFE_COUNT = "1.3.6.1.2.1.43.10.2.1.4"
SUPPLY = "1.3.6.1.2.1.43.11.1.1"
SUPPLY_TYPE = f"{SUPPLY}.5"
SUPPLY_DESCR = f"{SUPPLY}.6"
SUPPLY_MAX = f"{SUPPLY}.8"
SUPPLY_LEVEL = f"{SUPPLY}.9"

#: prtMarkerSuppliesTypeTC
SUPPLY_TYPES = {
    3: "toner",
    4: "waste_toner",
    5: "ink",
    6: "ink",
    7: "ink",
    8: "waste_ink",
    9: "opc",
    10: "developer",
    15: "fuser",
    20: "transfer_unit",
}
#: hrPrinterStatus
PRINTER_STATUS = {3: "idle", 4: "printing", 5: "warmup"}
#: IANA enterprise numbers of printer makers (sysObjectID).
PRINTER_MAKERS = {
    11: "HP",
    236: "Samsung",
    253: "Xerox",
    367: "Ricoh",
    641: "Lexmark",
    1248: "Epson",
    1347: "Kyocera",
    1602: "Canon",
    2001: "OKI",
    2385: "Sharp",
    2435: "Brother",
    18334: "Konica Minolta",
}


def _maker(object_id: Any) -> str | None:
    text = _text(object_id) or ""
    prefix = "1.3.6.1.4.1."
    number = text[len(prefix) :].split(".")[0] if text.startswith(prefix) else ""
    return PRINTER_MAKERS.get(int(number)) if number.isdigit() else None


def _first(table: dict[str, Any]) -> Any:
    return (
        table[min(table, key=lambda k: [int(p) for p in k.split(".") if p.isdigit()])]
        if table
        else None
    )


def parse_supplies(
    types: dict[str, Any],
    names: dict[str, Any],
    maxima: dict[str, Any],
    levels: dict[str, Any],
) -> list[dict[str, Any]]:
    """Supplies with their level in percent (None when the printer only
    says "some left" or does not know)."""
    supplies: list[dict[str, Any]] = []
    for index in sorted(
        names, key=lambda k: [int(p) for p in k.split(".") if p.isdigit()]
    ):
        name = _text(names.get(index))
        if not name:
            continue
        level = levels.get(index)
        maximum = maxima.get(index)
        percent = None
        if (
            isinstance(level, int)
            and level >= 0
            and isinstance(maximum, int)
            and maximum > 0
        ):
            percent = max(0, min(100, round(level * 100 / maximum)))
        supplies.append(
            {
                "name": name,
                "kind": SUPPLY_TYPES.get(types.get(index), "other"),
                "level": percent,
                # -3 = the printer only knows some is left.
                "some_left": level == -3,
            }
        )
    return supplies


class SnmpPrinterAdapter(SnmpSwitchAdapter):
    """Model, serial number, supplies and page counter of a network printer."""

    adapter_type: ClassVar[str] = "snmp_printer"
    name: ClassVar[str] = "Network printer (SNMP)"
    kind: ClassVar[str] = KIND_PRINTER

    async def async_get_data(self) -> DeviceData:
        """Read identity, status, supplies and the page counter."""
        async with self.client() as snmp:
            system = await snmp.get([SYS_NAME, SYS_OBJECT_ID])
            descr = await snmp.walk(HR_DEVICE_DESCR)
            status = await snmp.walk(HR_PRINTER_STATUS)
            serial = await snmp.walk(PRT_SERIAL)
            counts = await snmp.walk(PRT_LIFE_COUNT)
            macs = await snmp.walk(IF_PHYS_ADDRESS)
            supplies = parse_supplies(
                await snmp.walk(SUPPLY_TYPE),
                await snmp.walk(SUPPLY_DESCR),
                await snmp.walk(SUPPLY_MAX),
                await snmp.walk(SUPPLY_LEVEL),
            )
        mac = next(
            (
                m
                for k in sorted(macs)
                if (m := _mac_bytes(macs[k])) and m != "00:00:00:00:00:00"
            ),
            None,
        )
        model = _text(_first(descr))
        maker = _maker(system.get(SYS_OBJECT_ID))
        if model and maker and model.lower().startswith(maker.lower()):
            model = model[len(maker) :].strip() or model
        page_count = _first(counts)
        return DeviceData(
            kind=self.kind,
            name=_text(system.get(SYS_NAME)) or model or self.host or "Printer",
            host=self.host,
            manufacturer=maker,
            model=model,
            mac=mac,
            serial_number=_text(_first(serial)),
            supplies=supplies,
            page_count=page_count if isinstance(page_count, int) else None,
            printer_status=PRINTER_STATUS.get(_first(status)),
        )
