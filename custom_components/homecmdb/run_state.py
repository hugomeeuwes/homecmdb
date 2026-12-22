"""Whether a virtual machine or container runs.

The Proxmox VE and Docker connections tell it directly. Without a connection
the entities of a Home Assistant integration do: a "running" binary sensor,
or a status sensor with a value such as "stopped".
"""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import CLASS_CONTAINER, CLASS_VIRTUAL_MACHINE
from .models import ConfigurationItem
from .proxmox import KIND_CONTAINER, KIND_VM, proxmox_kind

RUNNING = "running"
STOPPED = "stopped"
#: States of QEMU / LXC guests and Docker containers.
RUN_STATES = frozenset(
    {
        RUNNING,
        STOPPED,
        "paused",
        "suspended",
        "exited",
        "restarting",
        "created",
        "dead",
        "removing",
    }
)


def set_run_state(ci: ConfigurationItem, state: str | None) -> None:
    """Store the state; what does not run is not online either.

    The other way round, a running machine that the network does not see
    stays offline: only an unknown status becomes online.
    """
    if not state:
        return
    ci.run_state = state.lower()
    if ci.run_state != RUNNING:
        ci.online = False
    elif ci.online is None:
        ci.online = True


def read_run_states(hass: HomeAssistant, cis: Iterable[ConfigurationItem]) -> bool:
    """Fill in the state from Home Assistant where no connection gave it.

    Returns whether any was found, so the caller knows to keep refreshing.
    """
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    found = False
    for ci in cis:
        if ci.run_state or not ci.present_in_ha or not ci.ha_device_id:
            continue
        guest = ci.ci_class in (CLASS_VIRTUAL_MACHINE, CLASS_CONTAINER)
        for device_id in ci.ha_device_ids or [ci.ha_device_id]:
            device = dev_reg.async_get(device_id)
            if device is None or not (
                guest
                or proxmox_kind(set(device.identifiers), device.model)
                in (KIND_VM, KIND_CONTAINER)
            ):
                continue
            if state := _device_run_state(hass, ent_reg, device_id):
                set_run_state(ci, state)
                found = True
                break
    return found


def _device_run_state(
    hass: HomeAssistant, ent_reg: er.EntityRegistry, device_id: str
) -> str | None:
    """A status sensor (more precise) or else the "running" binary sensor."""
    binary: str | None = None
    for entry in er.async_entries_for_device(ent_reg, device_id):
        state = hass.states.get(entry.entity_id)
        if state is None:
            continue
        if entry.domain == "sensor":
            value = state.state.lower()
            if value in RUN_STATES and (
                entry.translation_key in ("status", "state")
                or entry.entity_id.endswith(("_status", "_state"))
            ):
                return value
        elif (
            entry.domain == "binary_sensor"
            and state.attributes.get("device_class") == "running"
            and state.state in ("on", "off")
        ):
            binary = RUNNING if state.state == "on" else STOPPED
    return binary
