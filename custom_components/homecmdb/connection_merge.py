"""Merge what connections (devices HomeCMDB logs in on) report.

Generic per kind of device, never per network:

* Switch: the CI of the switch (found by MAC, IP or hostname; made when
  unknown) gets model, firmware and its ports. Switches with a MAC table
  place each MAC on the port where it is most specific: the port with the
  fewest MACs (an uplink sees everything behind it).
* Hypervisor: nodes, guests (VMs, containers) and the physical host form
  the stack ``guest -> runs_on -> node -> runs_on -> host``. Network items
  with the MAC of a guest's virtual network card run on that guest. PCI
  devices passed through to a guest become hardware CIs: part of the host,
  ``passthrough_to`` the guest. When the guest's own network faces (MACs of
  what runs on it, minus its virtual cards) are exactly as many as the
  passed-through network cards, they are paired in order (ports of one
  card have consecutive MACs and PCI functions).
* Printer: the CI of the printer (found by MAC, IP or hostname; made when
  unknown) gets model, serial number, supplies and page counter.
* Neighbour source (e.g. Pi-hole): its neighbours are merged with the
  router data; the application itself is the CI whose web interface is at
  the connection's address (e.g. from its HA integration), else one is made.
  It gets that address and runs on the machine with that address.
* Storage (a NAS): its CI gets the file systems and updates; disks are part
  of it, shared folders and virtual machines run on it. Containers a NAS
  reports itself are merged like those of a Docker connection, unless a
  Docker or Portainer connection already covers that machine.
* Containers (Docker, Portainer): ``container -> runs_on -> Docker engine
  -> runs_on -> machine`` (the CI with the engine's address, else one is
  made). Containers of one Compose project / stack are ``part_of`` one
  application CI. A CI whose web address is the machine's address and a
  port a container publishes runs on that container; network items with a
  container's own MAC (macvlan) too.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any
from urllib.parse import urlparse

from .adapters.devices import (
    KIND_CONTAINERS,
    KIND_HYPERVISOR,
    KIND_NEIGHBORS,
    KIND_PRINTER,
    KIND_STORAGE,
    KIND_SWITCH,
    DeviceData,
    Guest,
    Node,
)
from .const import (
    CLASS_APPLICATION,
    CLASS_CONTAINER,
    CLASS_FILE_SYSTEM,
    CLASS_HARDWARE,
    CLASS_HYPERVISOR,
    CLASS_NETWORK_DEVICE,
    CLASS_SERVICE,
    CLASS_UNKNOWN,
    CLASS_VIRTUAL_MACHINE,
    REL_CONNECTED_TO,
    REL_PART_OF,
    REL_PASSTHROUGH,
    REL_RUNS_ON,
    SOURCE_CONNECTION,
    SOURCE_GUESS,
    SOURCE_MANUAL,
    SOURCE_ROUTER,
)
from .cve import is_generic_model
from .models import ConfigurationItem, Interface, Relationship
from .names import disk_name
from .proxmox import (
    DOMAIN_PROXMOX,
    host_matches,
    other_machine,
    same_name,
    url_host,
)
from .run_state import set_run_state

# Fields a connection may fill in (never over a manual value).
_IDENTITY = ("manufacturer", "model", "firmware", "hardware_version")


_SOFTWARE_CLASSES = (CLASS_APPLICATION, CLASS_CONTAINER)


def _url_address(url: str) -> tuple[str, int] | None:
    """(host, port) of a URL, with the scheme's default port."""
    try:
        parsed = urlparse(url)
        port = parsed.port or {"http": 80, "https": 443}.get(parsed.scheme)
    except ValueError:
        return None
    if not parsed.hostname or port is None:
        return None
    return parsed.hostname.lower(), port


def _ip_only(address: str | None) -> str | None:
    """ "192.168.100.2/24" -> "192.168.100.2"; None when not an IP."""
    if not address:
        return None
    try:
        return str(ipaddress.ip_interface(address.strip()).ip)
    except ValueError:
        return None


def _disk_of(fs: dict[str, Any], disks: dict[str, str]) -> str | None:
    """The CI of the disk a file system is on: as reported, else by name."""
    if (disk := fs.get("disk")) in disks:
        return disks[disk]
    device = fs.get("device") or ""
    if device in disks:
        return disks[device]  # no partition table
    # sda1 is on sda; nvme0n1p2 on nvme0n1.
    base = re.sub(r"(?<=\d)p\d+$|(?<=[a-z])\d+$", "", device)
    return disks.get(base)


def ci_macs(ci: ConfigurationItem) -> set[str]:
    """The MAC addresses of an item, lower case."""
    return {i.address.lower() for i in ci.interfaces if i.kind == "mac"}


def _has_network_passthrough(guest: Guest) -> bool:
    return any(dev.is_network for dev in guest.passthrough)


def _same_card_block(a: str, b: str) -> bool:
    """MACs that differ only in the last byte: ports of one device."""
    return a[:-3] == b[:-3]


class ConnectionMergeMixin:
    """Part of InventoryManager: merging connection data."""

    cis: dict[str, ConfigurationItem]
    relationships: list[Relationship]
    _records: dict[str, dict[str, Any]]
    connections: dict[str, Any]
    #: Items kept apart although they have one address: their MACs differ.
    address_mismatches: list[dict[str, Any]]

    def _guests_named(self, name: str | None) -> list[Guest]:
        """Guests with this name that a hypervisor connection reports."""
        return [
            guest
            for _conn_id, coordinator in sorted(self.connections.items())
            if (data := coordinator.data) is not None and data.kind == KIND_HYPERVISOR
            for guest in data.guests
            if same_name(guest.name, name)
        ]

    def _merge_connections(self, now: str) -> None:
        """Merge the latest data of every connection."""
        switches: list[tuple[ConfigurationItem, DeviceData]] = []
        nas_containers: list[tuple[str, DeviceData, ConfigurationItem]] = []
        for conn_id, coordinator in sorted(self.connections.items()):
            data: DeviceData | None = coordinator.data
            if data is None:
                continue
            if data.kind == KIND_SWITCH:
                ci = self._connection_ci(conn_id, data, CLASS_NETWORK_DEVICE, now)
                ci.ports = [
                    {k: v for k, v in asdict(p).items() if k != "macs"}
                    for p in data.ports
                ]
                switches.append((ci, data))
            elif data.kind == KIND_HYPERVISOR:
                self._merge_hypervisor(conn_id, data, now)
            elif data.kind == KIND_NEIGHBORS:
                self._merge_application(conn_id, data, now)
            elif data.kind == KIND_CONTAINERS:
                self._merge_containers(conn_id, data, now)
            elif data.kind == KIND_STORAGE:
                nas = self._merge_storage(conn_id, data, now)
                if data.docker_hosts:
                    nas_containers.append((conn_id, data, nas))
            elif data.kind == KIND_PRINTER:
                ci = self._connection_ci(conn_id, data, CLASS_HARDWARE, now)
                if (
                    data.serial_number
                    and ci.sources.get("serial_number") != SOURCE_MANUAL
                ):
                    ci.serial_number = data.serial_number
                    ci.sources["serial_number"] = SOURCE_CONNECTION
                ci.supplies = data.supplies
                ci.page_count = data.page_count
                ci.printer_status = data.printer_status
        # After every Docker and Portainer connection: those tell more.
        for conn_id, data, nas in nas_containers:
            if not self._has_container_connection(nas, data.host):
                self._merge_containers(conn_id, data, now, machine=nas)
        if switches:
            self._place_on_switch_ports(switches)

    # --- Finding and making CIs -------------------------------------------

    def _find_device_ci(
        self,
        host: str | None,
        mac: str | None,
        exclude: set[str] | None = None,
        own_macs: Iterable[str] = (),
    ) -> ConfigurationItem | None:
        """The CI of a device by MAC, then by address or hostname.

        An item with the address but another MAC is another device, unless
        the MACs come from one block (a switch and its ports).
        """
        exclude = exclude or set()
        known = {m for m in (mac, *own_macs) if m}

        def possible(ci: ConfigurationItem) -> bool:
            macs = ci_macs(ci)
            return (
                not known
                or not macs
                or any(_same_card_block(a, b) for a in known for b in macs)
            )

        candidates = sorted(
            (c for c in self.cis.values() if c.ci_id not in exclude),
            key=lambda c: (not c.present_in_ha, not c.present_in_network),
        )
        if known:
            for ci in candidates:
                if known & ci_macs(ci):
                    return ci
            candidates = [ci for ci in candidates if possible(ci)]
        if host:
            for ci in candidates:
                if host_matches(host, ci.ip_addresses, ci.hostname):
                    return ci
            for ci in candidates:
                if url_host(ci.configuration_url) == host:
                    return ci
        return None

    def _record_ci(
        self, key: str, value: str, values: dict[str, Any], now: str, **extra: Any
    ) -> ConfigurationItem:
        """The CI of a record made by a connection (made once, kept)."""
        record_id = next(
            (i for i, r in self._records.items() if r.get(key) == value), None
        ) or self._new_record(now, **{key: value})
        record = self._records[record_id]
        sources = {k: SOURCE_CONNECTION for k, v in values.items() if v}
        self._apply_overrides(record, values, sources)
        ci = self.cis[record_id] = ConfigurationItem(
            ci_id=record_id,
            first_seen=record["first_seen"],
            present_in_ha=False,
            sources=sources,
            **values,
            **extra,
        )
        return ci

    def _connection_ci(
        self, conn_id: str, data: DeviceData, ci_class: str, now: str
    ) -> ConfigurationItem:
        """The CI of the device a connection logs in on (enriched or made)."""
        ci = self._find_device_ci(data.host, data.mac, own_macs=data.own_macs)
        if ci is None:
            other = self._find_device_ci(data.host, None) if data.mac else None
            values: dict[str, Any] = {
                "name": data.name,
                "ci_class": ci_class,
                **{k: getattr(data, k) for k in _IDENTITY},
            }
            ci = self._record_ci(
                "connection",
                conn_id,
                values,
                now,
                ip_addresses=[data.host] if _ip_only(data.host) else [],
                interfaces=[Interface("mac", data.mac)] if data.mac else [],
            )
            if other is not None and other is not ci and _ip_only(data.host):
                self.address_mismatches.append(
                    {
                        "ip": data.host,
                        "current": [(data.mac, ci.ci_id)],
                        "former": [(m, other.ci_id) for m in sorted(ci_macs(other))],
                    }
                )
        else:
            for key in _IDENTITY:
                val = getattr(data, key)
                if val and ci.sources.get(key) != SOURCE_MANUAL:
                    setattr(ci, key, val)
                    ci.sources[key] = SOURCE_CONNECTION
            # Found by its web address: the address it was reached on is its IP.
            if (ip := _ip_only(data.host)) and ip not in ci.ip_addresses:
                ci.ip_addresses.insert(0, ip)
                ci.sources.setdefault("ip_addresses", SOURCE_CONNECTION)
            if ci.ci_class == CLASS_UNKNOWN or ci.sources.get("ci_class") in (
                SOURCE_GUESS,
                SOURCE_ROUTER,
            ):
                ci.ci_class = ci_class
                ci.sources["ci_class"] = SOURCE_CONNECTION
                ci.class_reason = None
            # Made before the device was known on the network: fold it in.
            old = next(
                (
                    i
                    for i, r in self._records.items()
                    if r.get("connection") == conn_id and i != ci.ci_id
                ),
                None,
            )
            target = self._records.get(ci.ci_id)
            if old is not None and target is not None:
                self._absorb_record(target, self._records.pop(old))
                self.cis.pop(old, None)
        ci.connection = self.connections[conn_id].adapter.adapter_type
        return ci

    def _merge_application(self, conn_id: str, data: DeviceData, now: str) -> None:
        """An application a connection logs in on, and the machine it runs on."""
        ip = _ip_only(data.host)
        app = next(
            (
                c
                for c in self.cis.values()
                if data.host and url_host(c.configuration_url) == data.host
            ),
            None,
        )
        if app is None:
            values: dict[str, Any] = {
                "name": data.name,
                "ci_class": CLASS_APPLICATION,
                **{k: getattr(data, k) for k in _IDENTITY},
            }
            app = self._record_ci(
                "connection", conn_id, values, now, ip_addresses=[ip] if ip else []
            )
        else:
            for key in _IDENTITY:
                val = getattr(data, key)
                if (
                    val
                    and not getattr(app, key)
                    and app.sources.get(key) != SOURCE_MANUAL
                ):
                    setattr(app, key, val)
                    app.sources[key] = SOURCE_CONNECTION
            if ip and ip not in app.ip_addresses:
                app.ip_addresses.insert(0, ip)
                app.sources.setdefault("ip_addresses", SOURCE_CONNECTION)
        app.connection = self.connections[conn_id].adapter.adapter_type
        machine = self._find_device_ci(data.host, None, exclude={app.ci_id})
        if machine is None or any(
            r.from_ci == app.ci_id and r.type == REL_RUNS_ON for r in self.relationships
        ):
            return
        self.relationships.append(
            Relationship(app.ci_id, machine.ci_id, REL_RUNS_ON, SOURCE_CONNECTION)
        )

    # --- Storage (NAS) -----------------------------------------------------

    def _merge_storage(
        self, conn_id: str, data: DeviceData, now: str
    ) -> ConfigurationItem:
        """A NAS: its file systems and updates; its disks as hardware CIs."""
        nas = self._connection_ci(conn_id, data, CLASS_HARDWARE, now)
        nas.storage = {"filesystems": data.filesystems} if data.filesystems else {}
        if data.serial_number and nas.sources.get("serial_number") != SOURCE_MANUAL:
            nas.serial_number = data.serial_number
            nas.sources["serial_number"] = SOURCE_CONNECTION
        nas.pending_updates = [
            u
            for u in nas.pending_updates
            if u.get("source") not in ("packages", "system")
        ]
        if data.system_update:
            nas.pending_updates.append({"source": "system", **data.system_update})
        if data.updates:
            nas.pending_updates.append(
                {
                    "source": "packages",
                    "title": f"{data.name}: {len(data.updates)} package updates",
                    "installed": data.firmware,
                    "latest": f"{len(data.updates)} packages",
                    "count": len(data.updates),
                    "packages": [
                        u["package"] for u in data.updates[:30] if u["package"] != "?"
                    ],
                }
            )
        disks: dict[str, str] = {}  # device name -> CI id
        for disk in data.disks:
            name = disk_name(disk.get("vendor"), disk.get("model")) or disk["device"]
            values: dict[str, Any] = {
                "name": f"{name} ({disk['device']}, {nas.name})",
                "ci_class": CLASS_HARDWARE,
                "manufacturer": disk.get("vendor"),
                "model": disk.get("model"),
                "serial_number": disk.get("serial"),
            }
            ci = self._record_ci(
                "omv_disk",
                f"{conn_id}/{disk.get('serial') or disk['device']}",
                values,
                now,
                online=True,
                storage={
                    k: disk.get(k)
                    for k in (
                        "device",
                        "size",
                        "smart",
                        "wearout",
                        "type",
                        "system_disk",
                    )
                    if disk.get(k) is not None
                },
            )
            ci.connection = nas.connection
            self.relationships.append(
                Relationship(ci.ci_id, nas.ci_id, REL_PART_OF, SOURCE_CONNECTION)
            )
            disks[disk["device"]] = ci.ci_id
        # File systems (partitions): on their disk, or on the NAS when they
        # span several disks or the disk is not known (RAID, LVM).
        for fs in data.filesystems:
            where = fs.get("mountpoint") or fs.get("device") or fs.get("label")
            if not where:
                continue
            label = fs.get("label") or where
            place = [p for p in (fs.get("device"), nas.name) if p and p != label]
            ci = self._record_ci(
                "omv_filesystem",
                f"{conn_id}/{where}",
                {
                    "name": f"{label} ({', '.join(place)})",
                    "ci_class": CLASS_FILE_SYSTEM,
                },
                now,
                online=True,
                storage={"filesystem": fs},
            )
            ci.connection = nas.connection
            parent = _disk_of(fs, disks) or nas.ci_id
            self.relationships.append(
                Relationship(ci.ci_id, parent, REL_PART_OF, SOURCE_CONNECTION)
            )
        # Shared folders: a service each, running on the NAS.
        for share in data.shares:
            ci = self._record_ci(
                "omv_share",
                f"{conn_id}/{share['name']}",
                {"name": f"{share['name']} ({nas.name})", "ci_class": CLASS_SERVICE},
                now,
                online=True,
                storage={"share": share},
            )
            ci.connection = nas.connection
            self.relationships.append(
                Relationship(ci.ci_id, nas.ci_id, REL_RUNS_ON, SOURCE_CONNECTION)
            )
        # Virtual machines and system containers (LXC, jails) the NAS runs.
        runs_on = {
            r.from_ci: r.to_ci for r in self.relationships if r.type == REL_RUNS_ON
        }
        for guest in data.guests:
            ci = self._record_ci(
                "nas_guest",
                f"{conn_id}/{guest.guest_id}",
                {
                    "name": guest.name,
                    "ci_class": CLASS_VIRTUAL_MACHINE
                    if guest.kind == "vm"
                    else CLASS_CONTAINER,
                },
                now,
                online=guest.running,
            )
            ci.connection = nas.connection
            set_run_state(ci, guest.state)
            self._set_runs_on(ci.ci_id, nas.ci_id, runs_on)
            self._link_guest_macs(guest, ci, runs_on)
        return nas

    def _has_container_connection(
        self, nas: ConfigurationItem, host: str | None
    ) -> bool:
        """Whether a Docker or Portainer connection covers this machine.

        By the engine it reported there, or by its address (also when that
        connection could not be read yet).
        """
        for coordinator in self.connections.values():
            adapter = coordinator.adapter
            if adapter.kind == KIND_CONTAINERS and (
                (host and adapter.host == host)
                or host_matches(adapter.host, nas.ip_addresses, nas.hostname)
            ):
                return True
        return any(
            r.to_ci == nas.ci_id
            and r.type == REL_RUNS_ON
            and "docker_engine" in self._records.get(r.from_ci, {})
            for r in self.relationships
        )

    # --- Containers ---------------------------------------------------------

    def _merge_containers(
        self,
        conn_id: str,
        data: DeviceData,
        now: str,
        machine: ConfigurationItem | None = None,
    ) -> None:
        """Docker engines, their containers and Compose projects.

        ``machine``: where the engines run, when already known (a NAS).
        """
        known_machine = machine
        adapter_type = self.connections[conn_id].adapter.adapter_type
        runs_on = {
            r.from_ci: r.to_ci for r in self.relationships if r.type == REL_RUNS_ON
        }
        software = {
            c.ci_id
            for c in self.cis.values()
            if c.ci_class in _SOFTWARE_CLASSES or c.connection == adapter_type
        }
        ha_containers = [
            c
            for c in self.cis.values()
            if c.present_in_ha
            and c.ci_class == CLASS_CONTAINER
            # Only guessed to be a container: that is a merge suggestion
            # (duplicates.py), not a match on the name alone.
            and (
                c.sources.get("ci_class") == SOURCE_MANUAL
                or DOMAIN_PROXMOX in c.integrations
            )
        ]
        engines: dict[str, ConfigurationItem] = {}
        machines: dict[str, ConfigurationItem] = {}
        platforms = {h.key: h.platform for h in data.docker_hosts if h.platform}
        for host in data.docker_hosts:
            # Web interfaces at a published port are apps in containers,
            # not the machine itself.
            published = {
                (str(host.address).lower(), port)
                for item in data.containers
                if item.host == host.key
                for port in item.ports
            }
            in_container = {
                c.ci_id
                for c in self.cis.values()
                if c.configuration_url
                and _url_address(c.configuration_url) in published
            }
            machine = (
                known_machine
                or (
                    self._find_device_ci(
                        host.address, None, exclude=software | in_container
                    )
                    if host.address
                    else None
                )
                or self._record_ci(
                    "docker_machine",
                    f"{conn_id}/{host.key}",
                    {"name": host.name, "ci_class": CLASS_HARDWARE},
                    now,
                    ip_addresses=[ip] if (ip := _ip_only(host.address)) else [],
                )
            )
            engine = self._record_ci(
                "docker_engine",
                f"{conn_id}/{host.key}",
                {
                    "name": f"Docker ({host.name})",
                    "ci_class": CLASS_APPLICATION,
                    "manufacturer": "Docker",
                    "model": "Docker Engine",
                    "firmware": host.engine_version,
                },
                now,
                online=host.online,
                container={"os": host.os} if host.os else {},
            )
            engine.connection = adapter_type
            engines[host.key] = engine
            machines[host.key] = machine
            if runs_on.get(engine.ci_id) != machine.ci_id:
                self._set_runs_on(engine.ci_id, machine.ci_id, runs_on)

        if adapter_type == "portainer":
            # Portainer itself: an application at the connection's address,
            # running on the machine there (made above when unknown).
            self._merge_application(conn_id, data, now)
            runs_on = {
                r.from_ci: r.to_ci for r in self.relationships if r.type == REL_RUNS_ON
            }

        stacks: dict[tuple[str, str], ConfigurationItem] = {}
        by_port: dict[tuple[str, int], ConfigurationItem] = {}
        for item in data.containers:
            engine = engines.get(item.host)
            if engine is None:
                continue
            values: dict[str, Any] = {
                "name": item.name,
                "ci_class": CLASS_CONTAINER,
                "model": item.image,
                "firmware": item.version,
            }
            ci = next((c for c in ha_containers if same_name(c.name, item.name)), None)
            if ci is None:
                ci = self._record_ci(
                    "docker_container",
                    f"{conn_id}/{item.host}/{item.name}",
                    values,
                    now,
                    online=item.running,
                )
            else:
                for key in ("model", "firmware"):
                    if values[key] and ci.sources.get(key) != SOURCE_MANUAL:
                        setattr(ci, key, values[key])
                        ci.sources[key] = SOURCE_CONNECTION
            ci.connection = adapter_type
            set_run_state(ci, item.state)
            ci.container = {
                k: v
                for k, v in (
                    ("image", item.image),
                    ("tag", item.tag),
                    ("state", item.state),
                    ("project", item.project),
                    ("ports", item.ports),
                    ("network_mode", item.network_mode),
                    ("image_ref", item.image_ref),
                    ("image_id", item.image_id),
                    ("platform", platforms.get(item.host)),
                )
                if v
            }
            if runs_on.get(ci.ci_id) != engine.ci_id:
                self._set_runs_on(ci.ci_id, engine.ci_id, runs_on)
            self._link_guest_macs(item, ci, runs_on)  # type: ignore[arg-type]
            if item.project:
                stack = stacks.get((item.host, item.project))
                if stack is None:
                    stack = stacks[(item.host, item.project)] = self._record_ci(
                        "docker_stack",
                        f"{conn_id}/{item.host}/{item.project}",
                        {"name": item.project, "ci_class": CLASS_APPLICATION},
                        now,
                        online=False,
                        container={"project": item.project},
                    )
                    stack.connection = adapter_type
                    self._set_runs_on(stack.ci_id, engine.ci_id, runs_on)
                stack.online = bool(stack.online or item.running)
                self.relationships.append(
                    Relationship(ci.ci_id, stack.ci_id, REL_PART_OF, SOURCE_CONNECTION)
                )
            machine = machines[item.host]
            address = next(
                (h.address for h in data.docker_hosts if h.key == item.host), None
            )
            addresses = {
                *machine.ip_addresses,
                *([address] if address else []),
                *([machine.hostname] if machine.hostname else []),
            }
            for address in addresses:
                for port in item.ports:
                    by_port.setdefault((address.lower(), port), ci)

        if not by_port:
            return
        # A web interface at <machine>:<published port> runs in that container
        # (e.g. an HA integration's device of the app in the container).
        engine_ids = {e.ci_id for e in engines.values()}
        machine_ids = {m.ci_id for m in machines.values()}
        for ci in list(self.cis.values()):
            if (
                not ci.configuration_url
                or ci.ci_class
                in (CLASS_CONTAINER, CLASS_HYPERVISOR, CLASS_VIRTUAL_MACHINE)
                or ci.ci_id in engine_ids
                or ci.ci_id in machine_ids
            ):
                continue
            current = runs_on.get(ci.ci_id)
            if current is not None and current not in machine_ids:
                continue
            target = by_port.get(_url_address(ci.configuration_url) or ("", 0))
            if target is not None and target.ci_id != ci.ci_id:
                self._set_runs_on(ci.ci_id, target.ci_id, runs_on)

    # --- Switches -----------------------------------------------------------

    def _place_on_switch_ports(
        self, switches: list[tuple[ConfigurationItem, DeviceData]]
    ) -> None:
        """Link CIs to the switch port where their MAC is most specific."""
        best: dict[str, tuple[int, ConfigurationItem, str]] = {}
        switch_ids = {ci.ci_id for ci, _ in switches}
        for switch, data in switches:
            for port in data.ports:
                for mac in port.macs:
                    count = len(port.macs)
                    if mac not in best or count < best[mac][0]:
                        best[mac] = (count, switch, port.port)
        if not best:
            return
        ci_by_mac = {
            i.address: ci.ci_id
            for ci in self.cis.values()
            for i in ci.interfaces
            if i.kind == "mac"
        }
        wifi_linked = {
            r.from_ci
            for r in self.relationships
            if r.type == REL_CONNECTED_TO and r.source == "wifi"
        }
        placed: dict[str, str] = {}
        for mac, (_, switch, port) in best.items():
            ci_id = ci_by_mac.get(mac)
            if (
                ci_id is None
                or ci_id == switch.ci_id
                or ci_id in wifi_linked
                or ci_id in placed
            ):
                continue
            placed[ci_id] = switch.ci_id
            self.cis[ci_id].switch_port = f"{switch.name} · {port}"
        # A switch placed on another switch is not also behind the router.
        self.relationships = [
            r
            for r in self.relationships
            if not (
                r.type == REL_CONNECTED_TO
                and r.from_ci in placed
                and r.source in (SOURCE_ROUTER, "home_assistant")
            )
        ]
        for ci_id, switch_id in placed.items():
            if ci_id in switch_ids and self._is_ancestor(ci_id, switch_id):
                continue
            self.relationships.append(
                Relationship(ci_id, switch_id, REL_CONNECTED_TO, SOURCE_CONNECTION)
            )

    def _is_ancestor(self, ancestor: str, ci_id: str) -> bool:
        """Whether ``ancestor`` is upstream of ``ci_id`` (avoids loops)."""
        seen: set[str] = set()
        todo = [ci_id]
        while todo:
            current = todo.pop()
            if current == ancestor:
                return True
            if current in seen:
                continue
            seen.add(current)
            todo.extend(
                r.to_ci
                for r in self.relationships
                if r.from_ci == current and r.type == REL_CONNECTED_TO
            )
        return False

    # --- Hypervisors ----------------------------------------------------------

    def _merge_hypervisor(self, conn_id: str, data: DeviceData, now: str) -> None:
        """Nodes, guests, host hardware and passthrough from a hypervisor."""
        runs_on = {
            r.from_ci: r.to_ci for r in self.relationships if r.type == REL_RUNS_ON
        }
        ha_cis = [
            ci
            for ci in self.cis.values()
            if ci.present_in_ha and DOMAIN_PROXMOX in ci.integrations
        ]
        node_ci: dict[str, ConfigurationItem] = {}
        host_ci: dict[str, ConfigurationItem] = {}
        # (node, bridge) -> CI of the physical card behind that bridge.
        nic_by_bridge: dict[tuple[str, str], ConfigurationItem] = {}
        for node in data.nodes:
            ci = next(
                (
                    c
                    for c in ha_cis
                    if c.ci_class == CLASS_HYPERVISOR and same_name(c.name, node.name)
                ),
                None,
            ) or self._record_ci(
                "pve_node",
                f"{conn_id}/{node.name}",
                {
                    "name": node.name,
                    "ci_class": CLASS_HYPERVISOR,
                    "manufacturer": data.manufacturer,
                    "model": data.model,
                },
                now,
            )
            if ci.sources.get("model") != SOURCE_MANUAL and (
                not ci.model or is_generic_model(ci.model)
            ):
                ci.model, ci.manufacturer = data.model, data.manufacturer
                ci.sources["model"] = ci.sources["manufacturer"] = SOURCE_CONNECTION
            if data.firmware and ci.sources.get("firmware") != SOURCE_MANUAL:
                ci.firmware = data.firmware
                ci.sources["firmware"] = SOURCE_CONNECTION
            ci.connection = self.connections[conn_id].adapter.adapter_type
            ci.pending_updates = [
                u for u in ci.pending_updates if u.get("source") != "packages"
            ]
            if node.updates:
                main = next(
                    (u for u in node.updates if u["package"] == "pve-manager"), None
                )
                ci.pending_updates.append(
                    {
                        "source": "packages",
                        "title": f"{node.name}: {len(node.updates)} package updates",
                        "installed": main["installed"] if main else ci.firmware,
                        # Changes whenever the set of updates changes.
                        "latest": main["latest"]
                        if main
                        else f"{len(node.updates)} packages",
                        "count": len(node.updates),
                        "packages": [u["package"] for u in node.updates[:30]],
                    }
                )
            if node.online is not None and not ci.present_in_ha:
                ci.online = node.online
            node_ci[node.name] = ci
            # The physical machine: what the node already runs on, or the
            # network item with one of the node's addresses.
            addresses = [a for nic in node.nics if (a := _ip_only(nic.address))]
            if len(data.nodes) == 1 and data.host:
                addresses.append(data.host)
            host = self.cis.get(runs_on.get(ci.ci_id, ""))
            if host is None:
                for address in addresses:
                    host = self._find_device_ci(address, None, exclude={ci.ci_id})
                    if host is not None:
                        break
            if host is None:
                host = self._record_ci(
                    "pve_host",
                    f"{conn_id}/{node.name}",
                    {"name": f"{node.name} (host)", "ci_class": CLASS_HARDWARE},
                    now,
                    ip_addresses=addresses[:1],
                )
            elif host.ci_class == CLASS_UNKNOWN or host.sources.get("ci_class") in (
                SOURCE_GUESS,
            ):
                host.ci_class = CLASS_HARDWARE
                host.sources["ci_class"] = SOURCE_CONNECTION
                host.class_reason = None
            host_ci[node.name] = host
            if runs_on.get(ci.ci_id) != host.ci_id:
                self._set_runs_on(ci.ci_id, host.ci_id, runs_on)
            self._merge_host_disks(conn_id, node, host, now)
            nic_by_bridge.update(
                {
                    (node.name, bridge): nic_ci
                    for bridge, nic_ci in self._merge_host_nics(
                        conn_id, node, host, now
                    ).items()
                }
            )

        guest_ci: dict[str, ConfigurationItem] = {}
        ha_guests = [
            c for c in ha_cis if c.ci_class in (CLASS_VIRTUAL_MACHINE, CLASS_CONTAINER)
        ]
        for guest in data.guests:
            node = node_ci.get(guest.node)
            ci = next((c for c in ha_guests if same_name(c.name, guest.name)), None)
            if ci is None:
                ci = self._record_ci(
                    "pve_guest",
                    f"{conn_id}/{guest.guest_id}",
                    {
                        "name": guest.name,
                        "ci_class": CLASS_VIRTUAL_MACHINE
                        if guest.kind == "vm"
                        else CLASS_CONTAINER,
                    },
                    now,
                    online=guest.running,
                )
            ci.connection = self.connections[conn_id].adapter.adapter_type
            set_run_state(ci, guest.state)
            guest_ci[guest.guest_id] = ci
            if node is not None and runs_on.get(ci.ci_id) != node.ci_id:
                self._set_runs_on(ci.ci_id, node.ci_id, runs_on)
            self._link_guest_macs(guest, ci, runs_on)
            # The guest's virtual cards reach the network through the
            # host's physical card behind their bridge.
            for bridge in guest.bridges:
                nic = nic_by_bridge.get((guest.node, bridge))
                if nic is not None:
                    self.relationships.append(
                        Relationship(
                            ci.ci_id, nic.ci_id, REL_CONNECTED_TO, SOURCE_CONNECTION
                        )
                    )
                    break

        # What the network or HA knows under a guest's name runs on it
        # (when the Proxmox VE integration in HA did not link it already).
        skip = {c.ci_id for c in node_ci.values()} | {c.ci_id for c in host_ci.values()}
        for ci in list(self.cis.values()):
            if (
                ci.ci_id in runs_on
                or ci.ci_id in skip
                or ci.ci_class
                in (
                    CLASS_HYPERVISOR,
                    CLASS_VIRTUAL_MACHINE,
                    CLASS_CONTAINER,
                    # Named after its server ("sda1 (nas)"), but not one.
                    CLASS_FILE_SYSTEM,
                )
            ):
                continue
            for guest in data.guests:
                gci = guest_ci[guest.guest_id]
                if other_machine(
                    set(guest.macs),
                    ci_macs(ci),
                    passthrough=_has_network_passthrough(guest),
                ):
                    continue  # same name, but not a card of this guest
                if same_name(gci.name, ci.name) or same_name(gci.name, ci.hostname):
                    self._set_runs_on(ci.ci_id, gci.ci_id, runs_on)
                    break

        for guest in data.guests:
            host = host_ci.get(guest.node)
            if guest.passthrough and host is not None:
                self._merge_passthrough(
                    conn_id, guest, guest_ci[guest.guest_id], host, runs_on, now
                )

    def _merge_host_disks(
        self, conn_id: str, node: Node, host: ConfigurationItem, now: str
    ) -> None:
        """Physical disks of a hypervisor node: hardware, part of the host."""
        for disk in node.disks:
            name = disk_name(disk.get("vendor"), disk.get("model"))
            ci = self._record_ci(
                "pve_disk",
                f"{conn_id}/{node.name}/{disk.get('serial') or disk['device']}",
                {
                    "name": f"{name or disk['device']} ({disk['device']}, {node.name})",
                    "ci_class": CLASS_HARDWARE,
                    "manufacturer": disk.get("vendor"),
                    "model": disk.get("model"),
                    "serial_number": disk.get("serial"),
                },
                now,
                online=True,
                storage={
                    k: disk.get(k)
                    for k in ("device", "size", "smart", "wearout", "type")
                    if disk.get(k) is not None
                },
            )
            ci.connection = self.connections[conn_id].adapter.adapter_type
            self.relationships.append(
                Relationship(ci.ci_id, host.ci_id, REL_PART_OF, SOURCE_CONNECTION)
            )

    def _merge_host_nics(
        self, conn_id: str, node: Node, host: ConfigurationItem, now: str
    ) -> dict[str, ConfigurationItem]:
        """The host's own physical network cards that are in use.

        A card is in use when it is up or a member of a bridge or bond.
        Cards passed through to a guest are not up on the host; they come
        from the guest's passthrough list instead. Returns bridge -> card.
        """
        members = {port: nic for nic in node.nics for port in nic.ports}
        cards: dict[str, ConfigurationItem] = {}
        for nic in node.nics:
            if nic.kind != "eth" or not (nic.active or nic.name in members):
                continue
            ci = self._record_ci(
                "pve_nic",
                f"{conn_id}/{node.name}/{nic.name}",
                {"name": f"{nic.name} ({node.name})", "ci_class": CLASS_HARDWARE},
                now,
                interfaces=[Interface("nic", nic.name)],
                area=host.area,
                floor=host.floor,
            )
            ci.connection = self.connections[conn_id].adapter.adapter_type
            self.relationships.append(
                Relationship(ci.ci_id, host.ci_id, REL_PART_OF, SOURCE_CONNECTION)
            )
            cards[nic.name] = ci
        by_bridge: dict[str, ConfigurationItem] = {}
        for nic in node.nics:
            if nic.kind in ("bridge", "OVSBridge", "bond"):
                card = next((cards[p] for p in nic.ports if p in cards), None)
                if card is None:
                    # A bridge on a bond: follow the bond to its first card.
                    ports_of = {n.name: n.ports for n in node.nics}
                    bond = [q for p in nic.ports for q in ports_of.get(p, [])]
                    card = next((cards[p] for p in bond if p in cards), None)
                if card is not None:
                    by_bridge[nic.name] = card
        return by_bridge

    def _set_runs_on(self, from_ci: str, to_ci: str, runs_on: dict[str, str]) -> None:
        """Make ``from_ci`` run on ``to_ci`` (replacing a guessed parent)."""
        if from_ci == to_ci or self._runs_on_chain(to_ci, from_ci, runs_on):
            return
        self.relationships = [
            r
            for r in self.relationships
            if not (
                r.from_ci == from_ci
                and r.type == REL_RUNS_ON
                and r.source != SOURCE_MANUAL
            )
        ]
        self.relationships.append(
            Relationship(from_ci, to_ci, REL_RUNS_ON, SOURCE_CONNECTION)
        )
        runs_on[from_ci] = to_ci

    @staticmethod
    def _runs_on_chain(start: str, target: str, runs_on: dict[str, str]) -> bool:
        """Whether ``target`` is on the runs_on chain below ``start``."""
        seen: set[str] = set()
        current: str | None = start
        while current is not None and current not in seen:
            if current == target:
                return True
            seen.add(current)
            current = runs_on.get(current)
        return False

    def _link_guest_macs(
        self, guest: Guest, guest_ci: ConfigurationItem, runs_on: dict[str, str]
    ) -> None:
        """What the network knows under a guest's virtual MAC runs on it."""
        macs = set(guest.macs)
        if not macs:
            return
        for ci in list(self.cis.values()):
            if ci.ci_id == guest_ci.ci_id or ci.ci_class in (
                CLASS_HYPERVISOR,
                CLASS_VIRTUAL_MACHINE,
                CLASS_CONTAINER,
            ):
                continue
            if runs_on.get(ci.ci_id) != guest_ci.ci_id and any(
                i.kind == "mac" and i.address in macs for i in ci.interfaces
            ):
                self._set_runs_on(ci.ci_id, guest_ci.ci_id, runs_on)

    def _merge_passthrough(
        self,
        conn_id: str,
        guest: Guest,
        guest_ci: ConfigurationItem,
        host: ConfigurationItem,
        runs_on: dict[str, str],
        now: str,
    ) -> None:
        """Passed-through PCI devices: part of the host, given to the guest."""
        nics: list[ConfigurationItem] = []
        for dev in sorted(guest.passthrough, key=lambda d: d.pci_id):
            label = dev.device or ("Network card" if dev.is_network else "PCI device")
            ci = self._record_ci(
                "pci",
                f"{conn_id}/{guest.node}/{dev.pci_id}",
                {
                    "name": f"{label} ({dev.pci_id})",
                    "ci_class": CLASS_HARDWARE,
                    "manufacturer": dev.vendor,
                    "model": dev.device,
                },
                now,
                interfaces=[Interface("pci", dev.pci_id)],
                area=host.area,
                floor=host.floor,
            )
            ci.connection = self.connections[conn_id].adapter.adapter_type
            self.relationships.append(
                Relationship(ci.ci_id, host.ci_id, REL_PART_OF, SOURCE_CONNECTION)
            )
            self.relationships.append(
                Relationship(
                    ci.ci_id, guest_ci.ci_id, REL_PASSTHROUGH, SOURCE_CONNECTION
                )
            )
            if dev.is_network:
                nics.append(ci)
        if not nics:
            return
        virtual = set(guest.macs)
        faces = sorted(
            {
                i.address
                for ci_id, parent in runs_on.items()
                if parent == guest_ci.ci_id and (ci := self.cis.get(ci_id))
                for i in ci.interfaces
                if i.kind == "mac" and i.address not in virtual
            }
        )
        if len(faces) == len(nics):
            for nic, mac in zip(nics, faces, strict=True):
                # Shown on the card; the MAC itself stays with the system
                # that uses it (its IP, online state and problems).
                nic.interfaces.append(Interface("mac_in_guest", mac))
