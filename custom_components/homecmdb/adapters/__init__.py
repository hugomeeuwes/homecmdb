"""Router adapters. Register new adapters in ``ADAPTERS``."""

from __future__ import annotations

from .base import (
    CONF_VERIFY_SSL,
    AdapterAuthError,
    AdapterError,
    NetworkClient,
    NetworkSnapshot,
    RouterAdapter,
    RouterInfo,
    normalize_mac,
)
from .opnsense import OPNsenseAdapter

ADAPTERS: dict[str, type[RouterAdapter]] = {
    OPNsenseAdapter.adapter_type: OPNsenseAdapter,
}

__all__ = [
    "ADAPTERS",
    "CONF_VERIFY_SSL",
    "AdapterAuthError",
    "AdapterError",
    "NetworkClient",
    "NetworkSnapshot",
    "RouterAdapter",
    "RouterInfo",
    "normalize_mac",
]
