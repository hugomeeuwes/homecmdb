"""Export the inventory as an Excel workbook (.xlsx) or CSV.

The .xlsx file is written with the standard library only (an xlsx file is a
zip of a few XML files), so HomeCMDB needs no extra Python packages.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import escape

if TYPE_CHECKING:
    from .inventory import InventoryManager

Sheet = tuple[str, list[str], list[list[Any]]]

CI_COLUMNS = [
    "ci_id",
    "name",
    "ci_class",
    "class_reason",
    "manufacturer",
    "model",
    "firmware",
    "hardware_version",
    "serial_number",
    "area",
    "floor",
    "labels",
    "ip_addresses",
    "mac_addresses",
    "hostname",
    "online",
    "run_state",
    "last_seen",
    "first_seen",
    "transport",
    "energy_role",
    "energy_protocol",
    "energy_equipment_id",
    "battery_capacity_kwh",
    "battery_health",
    "battery_cycles",
    "connection_type",
    "access_point",
    "wifi_band",
    "wifi_network",
    "integrations",
    "in_home_assistant",
    "in_network",
    "manual",
    "disabled",
    "stale",
    "ha_device_id",
    "configuration_url",
    "purchase_date",
    "purchased_from",
    "purchase_price",
    "warranty_until",
    "end_of_life",
    "manual_url",
    "manual_file",
    "invoice_file",
    "notes",
]


def _text(value: Any) -> Any:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if value is None:
        return ""
    return value


def build_sheets(manager: InventoryManager) -> list[Sheet]:
    """Rows for each tab: CIs, relationships, problems and exceptions."""
    cis = manager.cis
    names = {ci_id: ci.name for ci_id, ci in cis.items()}

    ci_rows = []
    for ci in sorted(cis.values(), key=lambda c: c.name.lower()):
        data = ci.as_dict()
        data["mac_addresses"] = [i.address for i in ci.interfaces if i.kind == "mac"]
        data["access_point"] = names.get(ci.access_point or "", ci.access_point)
        data["in_home_assistant"] = bool(ci.ha_device_id) and ci.present_in_ha
        data["in_network"] = ci.present_in_network
        data["energy_protocol"] = ci.energy.get("protocol")
        data["energy_equipment_id"] = ci.energy.get("equipment_id")
        data["battery_capacity_kwh"] = ci.energy.get("battery_capacity")
        data["battery_health"] = ci.energy.get("battery_health")
        data["battery_cycles"] = ci.energy.get("battery_cycles")
        ci_rows.append([_text(data.get(col)) for col in CI_COLUMNS])

    rel_rows = [
        [
            names.get(r.from_ci, r.from_ci),
            r.type,
            names.get(r.to_ci, r.to_ci),
            r.source,
            r.from_ci,
            r.to_ci,
        ]
        for r in manager.relationships
    ]

    problem_rows: list[list[Any]] = []
    exception_rows: list[list[Any]] = []
    problems = getattr(manager, "problems", None)
    if problems is not None:
        for p in sorted(problems.problems.values(), key=lambda p: p.since):
            problem_rows.append(
                [
                    p.rule,
                    p.severity,
                    p.status,
                    ", ".join(names.get(c, c) for c in p.ci_ids),
                    p.since,
                    p.details.get("ip", ""),
                    p.reason or "",
                    ", ".join(p.ci_ids),
                ]
            )
        for exc in problems.exceptions:
            exception_rows.append(
                [
                    names.get(exc["ci_id"], exc["ci_id"]),
                    exc["rule"],
                    exc.get("reason") or "",
                    exc.get("created") or "",
                    exc.get("until") or "",
                    exc["ci_id"],
                ]
            )

    return [
        ("CIs", CI_COLUMNS, ci_rows),
        (
            "Relationships",
            ["from", "type", "to", "source", "from_ci_id", "to_ci_id"],
            rel_rows,
        ),
        (
            "Problems",
            [
                "rule",
                "severity",
                "status",
                "devices",
                "since",
                "ip",
                "reason",
                "ci_ids",
            ],
            problem_rows,
        ),
        (
            "Exceptions",
            ["device", "rule", "reason", "created", "until", "ci_id"],
            exception_rows,
        ),
    ]


def to_csv(columns: list[str], rows: list[list[Any]]) -> str:
    """One table as CSV (with BOM, so Excel reads UTF-8 correctly)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows(rows)
    return "﻿" + out.getvalue()


# Characters XML 1.0 does not allow; they would make Excel refuse the file.
_ILLEGAL_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _col(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def _cell(ref: str, value: Any, style: int = 0) -> str:
    s = f' s="{style}"' if style else ""
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"{s}><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"{s}><v>{value}</v></c>'
    text = escape(_ILLEGAL_XML.sub("", str(value)))
    return (
        f'<c r="{ref}" t="inlineStr"{s}><is><t xml:space="preserve">{text}</t></is></c>'
    )


def _sheet_xml(columns: list[str], rows: list[list[Any]]) -> str:
    last = _col(max(len(columns) - 1, 0))
    lines = [
        '<row r="1">'
        + "".join(_cell(f"{_col(i)}1", c, 1) for i, c in enumerate(columns))
        + "</row>"
    ]
    for r, row in enumerate(rows, start=2):
        cells = "".join(_cell(f"{_col(i)}{r}", v) for i, v in enumerate(row) if v != "")
        lines.append(f'<row r="{r}">{cells}</row>')
    widths = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{min(max(len(c), *(len(str(row[i])) for row in rows[:500]), 8) + 2, 60)}" customWidth="1"/>'
        if rows
        else f'<col min="{i + 1}" max="{i + 1}" width="{max(len(c), 8) + 2}" customWidth="1"/>'
        for i, c in enumerate(columns)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
        'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        f"<cols>{widths}</cols>"
        f"<sheetData>{''.join(lines)}</sheetData>"
        f'<autoFilter ref="A1:{last}{len(rows) + 1}"/>'
        "</worksheet>"
    )


def to_xlsx(sheets: list[Sheet]) -> bytes:
    """A workbook with one tab per sheet; bold, frozen header with filters."""
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rel_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    sheet_ct = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
    )
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{sheet_ct}"/>'
                for i in range(1, len(sheets) + 1)
            )
            + "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{rel_type}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{ns}"><sheets>'
            + "".join(
                f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
                for i, (name, _, _) in enumerate(sheets, start=1)
            )
            + "</sheets><definedNames>"
            + "".join(
                f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">'
                f"'{escape(name)}'!$A$1:${_col(max(len(cols) - 1, 0))}${len(rows) + 1}</definedName>"
                for i, (name, cols, rows) in enumerate(sheets)
            )
            + "</definedNames></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{i}" Type="{rel_type}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                for i in range(1, len(sheets) + 1)
            )
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{rel_type}/styles" Target="styles.xml"/>'
            "</Relationships>"
        ),
        "xl/styles.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            "</styleSheet>"
        ),
    }
    for i, (_, columns, rows) in enumerate(sheets, start=1):
        files[f"xl/worksheets/sheet{i}.xml"] = _sheet_xml(columns, rows)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()
