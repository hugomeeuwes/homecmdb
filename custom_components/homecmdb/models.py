"""Data model for HomeCMDB configuration items."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class Interface:
    """A network or radio interface of a CI."""

    kind: str  # mac, zigbee, bluetooth, ...
    address: str


@dataclass(slots=True)
class Relationship:
    """A directed relation between two CIs."""

    from_ci: str
    to_ci: str
    type: str
    source: str


@dataclass(slots=True)
class Member:
    """One source device that was merged into a CI (provenance)."""

    record_id: str
    ha_device_id: str | None
    name: str
    integrations: list[str]
    manufacturer: str | None = None
    model: str | None = None
    match: list[str] = field(default_factory=list)  # why it was merged


@dataclass(slots=True)
class Suggestion:
    """Two CIs that might be the same device (weak match)."""

    ci_a: str
    ci_b: str
    reason: str
    # Numbers behind the reason, for the text in the panel.
    detail: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class ConfigurationItem:
    """One configuration item (CI) in the inventory."""

    ci_id: str
    name: str
    ci_class: str
    first_seen: str
    ha_device_id: str | None = None  # main HA device (link in the panel)
    ha_device_ids: list[str] = field(default_factory=list)
    manufacturer: str | None = None
    model: str | None = None
    firmware: str | None = None
    hardware_version: str | None = None
    serial_number: str | None = None
    area: str | None = None
    floor: str | None = None
    labels: list[str] = field(default_factory=list)
    integrations: list[str] = field(default_factory=list)
    configuration_url: str | None = None
    interfaces: list[Interface] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    # Earlier private (random) MACs of this device, oldest first.
    previous_macs: list[str] = field(default_factory=list)
    # Seen only briefly (one visit); hidden sooner, see transient_days.
    transient: bool = False
    disabled: bool = False
    present_in_ha: bool = True
    manual: bool = False  # added by hand in the panel
    # Gone from Home Assistant and the network: the user may delete it.
    removable: bool = False
    # Network data from a router adapter (None = no adapter configured).
    ip_addresses: list[str] = field(default_factory=list)
    # Addresses the router still lists for this item (an old lease, a
    # reservation) while another device has them now (see address_use.py).
    former_ip_addresses: list[str] = field(default_factory=list)
    hostname: str | None = None
    online: bool | None = None
    # Virtual machines and containers: what the hypervisor or container engine
    # says (running, stopped, paused, exited, ...). An item that a VM was
    # folded into has the state of that VM.
    run_state: str | None = None
    last_seen: str | None = None
    # Where last_seen comes from: network (router, wifi, DNS) or home_assistant
    # (the newest report of one of its entities).
    last_seen_source: str | None = None
    # Every MAC of this network-only item is locally administered (a phone's
    # or watch's private address): it may change, so it is cleaned up sooner.
    random_mac: bool = False
    present_in_network: bool = False
    # Seen by the router only on an upstream (WAN / provider) interface,
    # such as a provider's IPTV gateway: outside the home network.
    upstream: bool = False
    # Subnet of the first private IPv4 address (configured IPAM subnets,
    # else its /24) and the router interface the device was seen on (with
    # VLANs this is one interface per VLAN). Used to group the map.
    subnet: str | None = None
    network_segment: str | None = None
    # Wifi data from an access point system (TP-Link Deco, ...).
    connection_type: str | None = None  # wired / wireless
    access_point: str | None = None  # CI id of the access point / mesh node
    wifi_band: str | None = None
    wifi_network: str | None = None  # main / guest / iot / ...
    # Why the class was guessed (hostname / vendor / model / random_mac).
    class_reason: str | None = None
    # How the device talks to the network: wifi, ethernet, thread, zigbee, ...
    transport: str | None = None
    # Data from a device HomeCMDB logs in on (switch ports, ...).
    connection: str | None = None  # adapter type of that connection
    ports: list[dict[str, Any]] = field(default_factory=list)  # switch ports
    switch_port: str | None = None  # "<switch> port 3" (switches with a MAC table)
    # Zigbee mesh (ZHA, Zigbee2MQTT): uplink router/coordinator and neighbours.
    mesh_parent: str | None = None  # CI id
    mesh_lqi: int | None = None
    mesh_role: str | None = None  # coordinator / router / end_device
    # [{"ci_id", "relationship", "lqi"}], best link first
    mesh_neighbors: list[dict[str, Any]] = field(default_factory=list)
    # Energy equipment (see energy.py): electricity_meter, p1_reader, ...
    energy_role: str | None = None
    # Extra facts, e.g. {"protocol": "DSMR 5.0", "equipment_id": "E0047..."}
    energy: dict[str, str] = field(default_factory=dict)
    # Made by HomeCMDB from another CI's data (a smart meter from its P1
    # reader): the CI id it was derived from.
    derived_from: str | None = None
    # The router's internet connection (see RouterInfo.wan).
    wan: dict[str, Any] = field(default_factory=dict)
    # Updates a source knows of besides HA update entities (router firmware,
    # host packages): [{"source", "title", "installed", "latest", "count"}].
    pending_updates: list[dict[str, Any]] = field(default_factory=list)
    # Storage: disks {"device", "size", "smart", "system_disk"} on a disk CI,
    # {"filesystems": [...]} on a NAS, {"filesystem": {...}} on a file system
    # CI (see adapters/omv.py).
    storage: dict[str, Any] = field(default_factory=dict)
    # Printers: supplies [{"name", "kind", "level", "some_left"}], counter.
    supplies: list[dict[str, Any]] = field(default_factory=list)
    page_count: int | None = None
    printer_status: str | None = None
    # Containers (Docker): image, tag, project, ports, state, network mode.
    container: dict[str, Any] = field(default_factory=dict)
    # Release cycle from endoflife.date (see outdated.py): product, release,
    # eol, is_eol, maintained, latest, link.
    support: dict[str, Any] = field(default_factory=dict)
    # Service mapping (see services.py): on a business service the CI ids it
    # needs, on any other CI the business services that need it.
    service_members: list[str] = field(default_factory=list)
    used_by_services: list[str] = field(default_factory=list)
    # Not seen for longer than the clean-up setting allows (hidden by default).
    stale: bool = False
    # Life cycle (entered by hand): purchase, warranty, end of life, manual.
    purchase_date: str | None = None  # YYYY-MM-DD
    purchased_from: str | None = None  # shop / supplier
    purchase_price: float | None = None
    warranty_until: str | None = None  # YYYY-MM-DD
    end_of_life: str | None = None  # YYYY-MM-DD (expected end of life / support)
    manual_url: str | None = None
    # Map icon chosen by hand: "mdi:<name>", "/local/..." or a small PNG
    # (data URL). Empty = the class icon or one guessed from the device.
    icon: str | None = None
    manual_file: str | None = None  # uploaded file, see manuals.py
    invoice_file: str | None = None  # uploaded file, see manuals.py
    notes: str | None = None
    # Which source supplied each field; manual values always win.
    sources: dict[str, str] = field(default_factory=dict)
    # Source devices when several HA devices were merged into this CI.
    members: list[Member] = field(default_factory=list)
    # Clearer names (see names.py): what the source called it before HomeCMDB
    # chose a better name, and a better name that is only a guess.
    original_name: str | None = None
    name_suggestion: str | None = None
    # Open ports and what they point to (see port_scan.py); empty = not scanned.
    port_scan: dict[str, Any] = field(default_factory=dict)
    port_scannable: bool = False  # little is known and it has a home address
    name_by_user: bool = False  # renamed by the user in Home Assistant

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return asdict(self)
