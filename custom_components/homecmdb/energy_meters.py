"""Dutch smart electricity meters by meter code (start of the equipment id).

Data: "DSMR info" by the Research group Energy Transition, Windesheim
University of Applied Sciences, https://github.com/energietransitie/dsmr-info
(dsmr-e-meters.csv), licensed CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Converted to a dict; unchanged
otherwise (duplicate codes: first row kept).

The equipment id (OBIS 0-0:96.1.1) is the meter code plus the serial
number: "E" plus four digits ("E0044..."), or else the first four
characters ("ZABF...").
"""

from __future__ import annotations

# code: (brand, model, phases, DSMR version)
METER_CODES: dict[str, tuple[str, str | None, int | None, str | None]] = {
    "KA2Z": ("Actaris", "ACE4000, GSMM", 1, None),
    "Z8BC": ("Actaris", "ACE4000, GTMM", 3, None),
    "ZABC": ("Actaris", "ACE4000, GTMM", 3, None),
    "E0001": ("Iskra", None, None, None),
    "E0015": ("Iskra", None, None, None),
    "E0016": ("Iskra", None, None, None),
    "E0017": ("Iskra", None, None, None),
    "E0033": ("Iskra", "AM550-ED1", 1, "5.0"),
    "E0034": ("Iskra", "AM550-TD2 (CDMA/GPRS)", 3, "5.0"),
    "E0043": ("Iskra", "AM550-ED1.01", 1, "5.0"),
    "E0044": ("Iskra", "AM550-TD2.01", 3, "5.0"),
    "E0050": ("Iskra", "AM550-TD2.02", 3, "5.0"),
    "E0053": ("Iskra", "AM550-ED1.04", 1, "5.0"),
    "E0054": ("Iskra", "AM550-TD2.04", 3, "5.0"),
    "E0066": ("Iskra", "AM550-TD2.12", 3, "5.0"),
    "KA6G": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KA6M": ("Iskra", "ME371-D1A52", 1, "3.0"),
    "KA6N": ("Iskra", "ME372-D1A52", 1, "3.0"),
    "KA6P": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KA6Q": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KA6R": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KA6X": ("Iskra", "ME382-D1A52 (PLC)", 1, "3.0"),
    "KAL6": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KAL7": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KAL8": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "KAL9": ("Iskra", "ME382-D1A52 (GSM/GPRS)", 1, "3.0"),
    "ZBBD": ("Iskra", "MT382-D2A52 (GSM/GPRS)", 3, "3.0"),
    "ZBBE": ("Iskra", "MT382-D2A42 (GSM/GPRS)", 3, "3.0"),
    "ZBBJ": ("Iskra", "MT382-D1A52 (GSM/GPRS)", 3, "3.0"),
    "ZBBK": ("Iskra", "MT382-D1A22 (GSM/GPRS)", 3, "3.0"),
    "ZBD9": ("Iskra", "MT382-D1A42 (GSM/GPRS)", 3, "3.0"),
    "ZBES": ("Iskra", "MT371-D1A52", 3, "3.0"),
    "ZBET": ("Iskra", "MT372-D1A52", 3, "3.0"),
    "ZBEU": ("Iskra", "MT382-D1A42 (GSM/GPRS)", 3, "3.0"),
    "ZBEV": ("Iskra", "MT382-D2A52 (GSM/GPRS)", 3, "3.0"),
    "ZBEW": ("Iskra", "MT382-D2A42 (GSM/GPRS)", 3, "3.0"),
    "ZBGB": ("Iskra", "MT382-D1A52 (GSM/GPRS)", 3, "3.0"),
    "ZBGC": ("Iskra", "MT382-D1A22 (GSM/GPRS)", 3, "3.0"),
    "ZBGD": ("Iskra", "MT382-D1A42 (GSM/GPRS)", 3, "3.0"),
    "ZBGE": ("Iskra", "MT382-D1A42 (GSM/GPRS)", 3, "3.0"),
    "KA6V": ("Itron", "ACE 4000 PP Mk3 (GTMM/GTS)", 1, None),
    "KA6W": ("Itron", "ACE431P2", 1, None),
    "ZABG": ("Itron", "ACE 4000 PP Mk3 (GTMM/GTS)", 3, None),
    "ZABH": ("Itron", "ACE433P2", 3, None),
    "E0002": ("Kaifa", "MA105", 1, "4.0"),
    "E0003": ("Kaifa", "MA304", 3, "4.2"),
    "E0009": ("Kaifa", "MA105", 1, "4.0"),
    "E0021": ("Kaifa", "MA304A", 3, "4.2.2"),
    "E0025": ("Kaifa", "MA105C", 1, "4.2.2"),
    "E0026": ("Kaifa", "MA304C", 3, "4.2.2"),
    "E0027": ("Kaifa", "MA105A", 1, "4.2.2"),
    "E0028": ("Kaifa", "MA304A", 3, "4.2.2"),
    "E0055": ("Kaifa", "MA105H2CNL", 1, "5.0"),
    "E0056": ("Kaifa", "MA304H4CNL (CDMA/GPRS)", 3, "5.0"),
    "E0060": ("Kaifa", "MA304H4CNL (CDMA/GPRS)", 3, "5.0"),
    "E0078": ("Kaifa", "SMR 5.5 MA105", 1, "5.5"),
    "E0079": ("Kaifa", "MA304 SMR5.5", 3, "5.5"),
    "K86K": ("Kamstrup", "686-18A-.2 (162BC)", 1, "3.0"),
    "KA6U": ("Kamstrup", "162JxC", 1, "3.0"),
    "ZAB9": ("Kamstrup", "684-31A-.2 (382BC)", 3, "3.0"),
    "ZABF": ("Kamstrup", "382JxC", 3, "3.0"),
    "E0004": ("Landis+Gyr", "ZCF110CBtFs2", 1, "4.0"),
    "E0005": ("Landis+Gyr", "ZMF110CBtFs2", 3, "4.0"),
    "E0013": ("Landis+Gyr", None, None, None),
    "E0018": ("Landis+Gyr", None, None, None),
    "E0019": ("Landis+Gyr", None, None, None),
    "E0030": ("Landis+Gyr", "ZMF110CCtFs2", 3, "4.2"),
    "E0031": ("Landis+Gyr", "ZCF110CCtFs2", 1, "4.2"),
    "E0032": ("Landis+Gyr", None, None, None),
    "E0035": ("Landis+Gyr", "ZCF110CCtFs2 (CDMA/GPRS)", 1, "5.0"),
    "E0036": ("Landis+Gyr", "ZMF110CCtFs2 (CDMA/GPRS)", 3, "5.0"),
    "E0040": ("Landis+Gyr", "ZMF110ACdFs2", 3, None),
    "E0045": ("Landis+Gyr", "ZCF110CCtFs2 CDMA", 1, "5.0"),
    "E0046": ("Landis+Gyr", "ZMF110CCtFs2 CDMA", 3, "5.0"),
    "E0051": ("Landis+Gyr", "CD2D", 1, "5.0"),
    "E0052": ("Landis+Gyr", "CM3D", 3, "5.0"),
    "E0067": ("Landis+Gyr", "CM3D", 3, "5.0"),
    "KAAE": ("Landis+Gyr", "ZCF120ABdFs2", 1, "3.0"),
    "ZAEX": ("Landis+Gyr", "ZMF120ABdFs2", 3, "3.0"),
    "ZAEZ": ("Landis+Gyr", "ZMF120ACdFs2", 3, "3.0"),
    "ZAMK": ("Landis+Gyr", "ZMF120ACds2", 3, "3.0"),
    "ZAML": ("Landis+Gyr", "ZMF120ABds2", 3, "3.0"),
    "E0006": ("Sagemcom", None, 1, None),
    "E0047": ("Sagemcom", "XS210 ESMR5", 1, "5.0"),
    "E0048": ("Sagemcom", "T210-D ESMR5", 3, "5.0"),
    "E0062": ("Sagemcom", "T211 ESMR5", 3, "5.0"),
    "E0058": ("ZIV", "5CTA3BCE000AAD0", 3, "5.0"),
    "E0063": ("ZIV", "5CTA1DCE000AAD0", 1, "5.0"),
    "E0068": ("ZIV", "5CTA1DCE000AAD0", 1, "5.0"),
    "E0069": ("ZIV", "5CTA3BCE000AAD0", 3, "5.0"),
    "E0076": ("ZIV", "5CTA1DCF000AAD0", 1, "5.0"),
    "E0077": ("ZIV", "5CTA3BCF000AAD0", 3, "5.0"),
    "E0089": ("ZIV", "5CTA1DCF000AAD0", 1, "5.0"),
    "E0090": ("ZIV", "5CTA3BCF000AAD0", 3, "5.0"),
}


def meter_code(equipment_id: str | None) -> str | None:
    """The meter code part of a (decoded) equipment id."""
    if not equipment_id or len(equipment_id) < 6:
        return None
    text = equipment_id.strip().upper()
    if text.startswith("E") and text[1:5].isdigit():
        return text[:5]
    return text[:4]


def lookup_meter(
    equipment_id: str | None,
) -> tuple[str, str | None, int | None, str | None] | None:
    """Brand, model, phases and DSMR version of a known meter code."""
    code = meter_code(equipment_id)
    return METER_CODES.get(code) if code else None
