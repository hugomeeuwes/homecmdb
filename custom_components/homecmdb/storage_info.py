"""How much HomeCMDB keeps on disk, for the advice in the module settings."""

from __future__ import annotations

import os

from homeassistant.core import HomeAssistant

from .backup import backup_dir
from .const import DOMAIN
from .manuals import documents_size

# Store keys of HomeCMDB, with the module each belongs to.
STORE_KEYS: tuple[tuple[str, str], ...] = (
    (f"{DOMAIN}.inventory", "inventory"),
    (f"{DOMAIN}.problems", "problems"),
    (f"{DOMAIN}.history", "history"),
    (f"{DOMAIN}.changes", "changes"),
    (f"{DOMAIN}.cve", "cve"),
    (f"{DOMAIN}.report", "report"),
    (f"{DOMAIN}.port_scan", "port_scan"),
)


def _sizes(hass: HomeAssistant) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for key, module in STORE_KEYS:
        try:
            sizes[module] = os.path.getsize(hass.config.path(".storage", key))
        except OSError:
            continue
    if documents := documents_size(hass):
        sizes["manuals"] = documents
    folder = backup_dir(hass)
    if folder.is_dir() and (
        backups := sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
    ):
        sizes["backups"] = backups
    return sizes


async def async_storage_sizes(hass: HomeAssistant) -> dict[str, int]:
    """Size in bytes of each HomeCMDB file in .storage (missing = not used)."""
    return await hass.async_add_executor_job(_sizes, hass)


def format_sizes(sizes: dict[str, int]) -> str:
    """One line per file, e.g. "inventory: 48 kB"; total last."""
    if not sizes:
        return "-"
    lines = [f"{module}: {max(size // 1024, 1)} kB" for module, size in sizes.items()]
    lines.append(f"= {max(sum(sizes.values()) // 1024, 1)} kB")
    return ", ".join(lines)
