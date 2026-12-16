# HomeCMDB

A configuration management database (CMDB) for your home network, as a Home Assistant integration. Think ServiceNow ITOM, but for the house: one inventory of every device and service, with relations between them.

**Status:** early development (v0.2.0). Requires Home Assistant 2026.11 or newer, installed through the Marketplace.

## What it does

- Builds an inventory of configuration items (CIs) automatically from the Home Assistant device, entity, area, floor and label registries.
- Classifies each CI (network device, IoT device, media device, client, application, operating system, service, hardware) from its integration and entities.
- Records interfaces (MAC, Zigbee, Bluetooth), area, floor, labels, firmware, serial number and the device's web interface.
- Derives capabilities (firmware update, restart, presence, battery, camera).
- Creates `connected_to` relations from HA's `via_device` links (for example a Zigbee lamp via its coordinator).
- Keeps a stable CI id, first-seen date and manual overrides; manual values always win over HA.
- Merges devices that reach HA through several integrations (for example Cast and Android TV Remote, DLNA and SmartThings, Tuya and xtend_tuya) into one CI (v0.4). Strong identifiers merge automatically: MAC address, UPnP UDN, Bluetooth/Zigbee address, serial number, or the same vendor device id. A matching name is only shown as a suggestion. In the panel you can merge items yourself, split a source device off again, or mark a suggestion as "not the same". Each merged CI lists its source devices and why they matched.
- Keeps CIs whose HA device was removed, flagged as no longer present.
- Detects problems with fixed rules (v0.5), checked on a schedule (default every 5 minutes) and on every inventory change:
  - **Offline**: a device the router saw online has been gone for 15 minutes, or (without router data) all its enabled entities have been unavailable for 15 minutes. Phones/computers (`client`) and unclassified network devices are skipped, because they come and go.
  - **New device**: the router sees a device that HA does not know and that appeared after problem detection was first switched on (so existing devices do not flood the list).
  - **IP conflict**: one IP address is actively used by more than one device for over 20 minutes. Only live evidence counts (a current ARP entry, an online lease), so a stale lease or the lingering ARP entry of a device that left is not a conflict. When the devices look like one device (same hostname, a merge suggestion, a private/random MAC address), the problem says so and offers to merge them.
  - **Update available** (v0.10): an update entity in HA (device firmware, an app/add-on, the operating system) that belongs to a CI offers a newer version. Besides the usual options, an update can be ignored *until the next version*: it comes back as soon as a newer version than the ignored one is offered.
  Problems show at the top of the panel, with a ⚠ in the list and in the details. Each problem can be ignored *once* (until it is solved; good for "I know this new device") or with an *exception* for that device and problem type, with a reason and an optional end date. The sensor *Open problems* counts what is not ignored, and the event `homecmdb_problem_opened` fires for each new open problem, for your own notifications.
- Adds a **HomeCMDB** page to the sidebar (admins only): a searchable, sortable list of all CIs with filters for class, source (HA, router or both), online status, and a toggle between devices and software/services. Click a row for the details, relations and a link to the device in HA. The list updates live.
- **Network map** (v0.11): switch the panel from *List* to *Map* to see how everything hangs together: router → mesh nodes/switches → devices, Zigbee coordinator → Zigbee devices, physical host → hypervisor → VMs → apps. The list filters and search apply; items on the way up (router, mesh node, host) stay visible in faded form for context. Colours show the kind of device, the border shows online/offline and open problems (orange/red). Click a node for its details. The map uses [Cytoscape.js](https://js.cytoscape.org/) (MIT), shipped with the integration (no internet needed), and is only loaded when you open the map; the layout is calculated in your browser, not on the Home Assistant host.
  Map filters (v0.12): pick one **system** (integration: Zigbee/ZHA, Hue, SmartThings, Tuya, Matter, ...), switch relation layers on or off (network, device links, runs on, depends on), or show only the branch of the selected item.
- **Home Assistant machine** (v0.12): the Supervisor's OS runs on the host, Core, Supervisor and apps run on the OS; a Connect ZBT-1/ZBT-2 stick hangs off the HA machine and the ZHA/deCONZ/Z-Wave coordinator off the stick. The main mesh node (e.g. the main Deco) hangs off the router, satellites without a known uplink off the main node. Devices named after a Proxmox VM (also with a domain, like `openmediavault.lan`) run on that VM, whatever their class.
- Exposes sensors with the number of CIs and open problems, and the websocket commands (`homecmdb/inventory`, `homecmdb/problems`, `homecmdb/subscribe`, ...) used by the panel.
- Options: leave out devices from chosen integrations; scan schedule for discovery and for problem checks, from every minute to once a day, or *manually* (v0.7). The panel has a **Scan now** button.
- **Add devices by hand** (with or without IP/MAC) for things HA and the router cannot see; **export** to Excel (tabs: items, relations, problems, exceptions) or CSV from the panel (v0.8).
- **Proxmox VE layers** (v0.9): with the Proxmox VE integration in HA, the node becomes a *hypervisor* that runs on the physical host (the network device with the Proxmox address, or a generated hardware item), VMs and containers run on the node, and what HA or the router knows under a VM's name runs on that VM. Add your own relations (part of, passed through to, depends on, ...) in the detail panel, e.g. for NICs passed through to a VM.
- **Better classification** (v0.13): devices that no integration rule classifies get a class from generic hints: words in the host name or device name (iPhone, Galaxy, DESKTOP-…, ESP_…, TV, …), the manufacturer that the MAC address belongs to (Espressif and Tuya are smart devices, Sonos is media, …) and a private (random) MAC address, which almost always belongs to a phone, tablet or watch. The details show why (“guessed from host name”); a class set by hand always wins.
- **Clean-up of old items** (v0.13): under *Clean up old items*, choose after how many days (default 30, or never) items that are gone count as old: seen only by the router and not online since, or removed from HA. Old items are hidden (*Show old items* in the panel shows them) or forgotten. Forgetting only deletes items without anything entered by hand (own values, merges, relations); those are hidden instead. Items come back by themselves when they reappear.
- **Changing private MACs and brief visitors** (v0.31): a device that picks a new random (private) MAC keeps its host name; network-only items with a private MAC and the same specific host name become one item that remembers its earlier MACs (generic names such as *iPhone* or *android* never count; can be switched off). Items seen for less than a day are marked *seen briefly* and hidden or forgotten sooner (default after 1 day).
- **Changing private MACs and brief visitors** (v0.27): a device that picks a new random (private) MAC keeps its host name; network-only items with a private MAC and the same specific host name become one item that remembers its earlier MACs (generic names such as *iPhone* or *android* never count; can be switched off). Items seen for less than a day are marked *seen briefly* and hidden or forgotten sooner (default after 1 day).
- **Priorities** (v0.32): every problem and suggestion gets a priority (1-99, shown as high/medium/low) from its severity, the kind of problem (a known exploited vulnerability or an IP conflict outranks an expiring warranty) and its impact (routers, switches, access points, hypervisors and Zigbee coordinators count more, the more devices hang off them). The panel, the device details and the dashboard card show the most important first.
- **Remarks** (v0.32): every item, also software, has a *Remarks* field near the top of its details (the earlier lifecycle notes).
- **Sleepy devices** (v0.32): devices with a battery and Zigbee end devices get a longer offline grace period (*Sleepy devices offline after*, default 12 hours). HomeCMDB also learns per device how long it is normally away before it comes back by itself (two or more outages up to a day; the second longest counts, times 1.5).
- **New devices apart** (v0.32): new devices are news, not problems: the panel lists them separately with *Confirm all*, and they do not count as open problems (the sensor has a `new_devices` attribute). The problem list starts folded.
- **Name suggestions** (v0.32): no merge suggestion from a name that fits several devices (e.g. "Raspberry Pi" next to two different Raspberry Pis), unless those carry exactly the same name (one device seen by several integrations).
- **Schedules and maintenance** (v0.34): an exception can hold only on certain days/times (22:00-06:00 runs past midnight) and/or only while an entity has a state (e.g. `input_boolean.vacation` is `on`). Maintenance windows (once, weekly, or *1 h / 4 h maintenance now* in the panel) hold back problems that start inside them: no event, not counted; if still there afterwards they open normally.
- **Investigate** (v0.34): every problem has *Investigate*: a checklist for that kind of problem and, when an AI is set up in Home Assistant (an AI Task entity or a conversation agent, any provider or local), *Ask AI*. The AI gets a short brief (the problem, the device, what it hangs off, recent changes, earlier problems) and can only answer; nothing is sent unless you ask.
- **Wifi, Thread, Zigbee** (v0.13): each device shows how it connects (filter *Connection*). Matter devices that report Thread diagnostics hang off a *Thread* network item (per network name) and that off the border router (OpenThread Border Router / Thread integration); Matter over wifi hangs off its access point or the router. Pick system *Matter* and connection *Thread* or *Wifi* on the map to see each part.
- **Read-only router key** (v0.13): the router settings explain how to make a read-only API user. Once a day HomeCMDB checks whether the key can read pages it does not need (OPNsense: firewall rules, system status); if so, the router gets a problem *Router key has more rights than needed*.
- **Dashboard card** (v0.13): add the card *HomeCMDB* (`type: custom:homecmdb-card`) to any dashboard for open problems and updates at a glance, also for non-admin users. Options: `title`, `show: all | problems | updates`, `max_items`, `entity`. Tapping opens the panel.
- **Vulnerabilities (CVE)** (v0.13, off by default, under *Extra modules*): once a day, devices with a manufacturer, model and firmware version get a CPE product name (found in the NVD CPE dictionary, or set by hand in the details), the NVD CVEs of that product are matched to the firmware version locally, and ranked with CISA KEV (actively exploited) and FIRST EPSS. Results show as a *Known vulnerabilities* problem per device. Only product names and CVE ids are sent; everything is cached locally. An optional free NVD API key makes the first check faster.
- **Connections and suggestions** (v0.14): under *Connections* HomeCMDB can log in (read only) on devices that tell more than Home Assistant does: **Proxmox VE** (API token with the role *PVEAuditor*: virtual network cards per VM/container, PCI passthrough, host interfaces) and **TP-Link Easy Smart switches** (TL-SG105E/108E/116E/1016DE...: model, firmware and per-port link status; these models have no MAC table, so devices are linked to a port by hand). Devices where logging in would help (Proxmox, an Easy Smart switch, OPNsense without router adapter, or a Pi-hole, Synology, UniFi, printer or alarm panel that HA does not know yet) show up as *Suggestions* in the panel, in the details and in the settings; they are not counted as problems and can be ignored. A token that can do more than read is reported.
- **Router ports and passthrough NICs** (v0.14): the router's own interfaces (permanent ARP entries, its web address, and a neighbouring MAC without a DHCP lease) belong to the router item. PCI devices passed through to a VM become hardware items, part of the host and *passed through to* the VM; network cards are paired with the MACs of the system in that VM when the counts match. Network items with a VM's virtual MAC run on that VM.
- **Privilege test** (v0.14): saving the router settings tests each needed OPNsense privilege (✅/❌/➖) and lets you fix missing ones before saving.
- Optional router adapter (v0.2): reads the ARP table and DHCP leases from your router on the discovery schedule. Adds IP addresses, hostname, online status and last-seen time to known devices, and adds devices that HA does not know as CIs of class `unknown`. Network-only devices are kept across restarts and merged into the HA device when HA later learns the same MAC.
- **Purchase, warranty and manual** (v0.23): per device you can enter purchase date, shop, price, warranty end, expected end of life, notes and a manual (a link, or a PDF/image/text file of at most 15 MB stored in `/config/homecmdb/manuals`, opened through a signed link that only works for logged-in users). The panel view *Warranty* lists these items sorted by warranty date. Problem rules *Warranty ends soon* (warning a chosen number of days before, default 30; info for as long after) and *End of life* (info before, warning once reached). All fields are in the Excel/CSV export.
- **Back-up and restore**: one zip in `/config/homecmdb/backups` with every HomeCMDB store (`.storage/homecmdb.*`: edits, merges, manual devices and relations, ignores and exceptions, history, changes, CVE cache), the HomeCMDB settings (including connection passwords and API keys, so keep a downloaded back-up safe) and optionally the uploaded manuals and invoices. Made automatically at night (default every 7 days, the newest 8 are kept) and by hand in the panel view *Report & back-up*, where you can also download, upload, delete and restore. A restore first backs up the current state, then reloads HomeCMDB with the restored data and settings.
- **Weekly report**: on a chosen day and hour (default Monday 08:00) a summary of the past 7 days: new and gone devices and other changes (needs the change history), problems opened, solved and still open, warranty/end of life, low batteries, certificates, vulnerabilities and the last back-up. Shown in the panel, fired as event `homecmdb_weekly_report` with the counts (for your own phone notification, for example) and optionally posted as a Home Assistant notification. Settings under *Back-up and weekly report*.

## Install from a private repository

While the repository is private, the Marketplace cannot install it. Use `install.sh` from the Terminal / SSH app in Home Assistant instead. You need a fine-grained GitHub token with read-only access to *Contents* of this repository.

```bash
read -rsp "GitHub token: " T && echo && curl -fsSL -H "Authorization: Bearer $T" -H "Accept: application/vnd.github.raw" https://api.github.com/repos/hugomeeuwes/homecmdb/contents/install.sh | HOMECMDB_TOKEN="$T" bash
```

The script installs the latest release (or `main` when there is none) into `custom_components/homecmdb`, keeps the previous version in `.homecmdb/previous`, stores the token in `.homecmdb/token` (mode 600) and offers to restart Home Assistant. To update, run `bash /config/.homecmdb/install.sh`. Set `HOMECMDB_REF` to install a specific branch or tag.

Note: `.homecmdb/token` is part of Home Assistant backups. Revoke the token on GitHub if a backup leaks.

## Router adapters

HomeCMDB works without a router adapter. Configure one under the integration's options, *Router*.

| Router | Notes |
| --- | --- |
| OPNsense | REST API with key and secret. Make a separate user (System → Access → Users, scrambled password, no login shell) with only these privileges: *Lobby: Dashboard*, *Diagnostics: ARP Table* and the leases page of your DHCP server (*Status: DHCP leases*, from 26.1 *Services: ISC DHCPv4: Leases*; *Services: DHCP: Kea(v4)*; or *Services: Dnsmasq DNS/DHCP: Settings*). Then create an API key for that user. A root key works, but HomeCMDB will advise against it. |

## Connections

| Device | Notes |
| --- | --- |
| Proxmox VE | API token (`user@pve!token`). Make a user `homecmdb@pve`, an API token for it (privilege separation on), and give both the user and the token the role *PVEAuditor* on `/` (with privilege separation a token only gets what both may do). Only `.Audit` rights: it can read, never change. |
| TP-Link Easy Smart switch | Web interface login (admin; these switches have no read-only user). HomeCMDB logs out after each read. Plain HTTP: use on a trusted network only. |

To add another device, subclass `DeviceAdapter` in `adapters/devices.py` (return `DeviceData` with ports, nodes or guests) and register it in `CONNECTION_ADAPTERS`.

HomeCMDB also suggests Home Assistant integrations for network devices: devices Home Assistant discovered (DHCP, zeroconf, SSDP) but that were not added, and devices whose MAC prefix or host name matches the DHCP matcher of an integration that is not set up yet. These suggestions are shown in the panel and can be ignored like any other.

To add another router, subclass `RouterAdapter` in `custom_components/homecmdb/adapters/` (implement `options_schema`, `async_get_router_info` and `async_get_clients`; optionally `async_excess_privileges`) and register it in `ADAPTERS`.

## Wifi sources

HomeCMDB also reads mesh wifi and access point systems through the Home Assistant integration you already use for them. Nothing to configure: when the integration is set up, each client gets its access point, band (2.4/5/6 GHz), wired or wireless, and network (main, guest, ...), plus a *connected to* relation to its access point. Satellites are linked to the main node. Exclude the integration under *Sources* to turn this off.

| System | Integration | Notes |
| --- | --- | --- |
| TP-Link Deco | [ha-tplink-deco](https://github.com/amosyuen/ha-tplink-deco) (`tplink_deco`, custom) | Uses the device trackers it creates for Decos and clients. |
| Ubiquiti UniFi | UniFi Network (`unifi`) | Access point (`ap_mac`), band, SSID, guest; wired clients. |
| AVM FRITZ!Box | FRITZ!Box Tools (`fritz`) | Box or repeater a client is on (mesh), LAN/WLAN, SSID. |
| MikroTik | MikroTik (`mikrotik`) | Wireless clients and SSID. |
| TP-Link Omada, ASUSWRT, Netgear, Keenetic, Huawei LTE, Ruckus Unleashed, Vodafone Station, Nmap Tracker | their core integrations | MAC, IP, host name and online, also without a router adapter. |

Any integration whose trackers name the access point can be added: subclass `TrackerSource` (or `WifiSource` for something else) in `custom_components/homecmdb/wifi.py` and register it in `WIFI_SOURCES`. A device that one of these integrations only created to hang a client's tracker on is classified as the client it is, not as a router.

## REST API

Other applications can read the CMDB over Home Assistant's own web server, with a long-lived access token of an administrator (profile page in HA, *Security*). Read-only; switch it off under *Modules* (REST API).

```bash
curl -H "Authorization: Bearer $TOKEN" http://homeassistant.local:8123/api/homecmdb/v1/cis
```

| Endpoint | What |
| --- | --- |
| `GET /api/homecmdb/v1` | Version, counts, endpoints, and from when the change history is complete (`history_from`). |
| `GET /api/homecmdb/v1/cis` | All items with their outgoing relations. `?since=<ISO time>` only returns items added or changed since then plus `deleted` (ids of removed items); `full: true` means the history did not reach back that far and the list is complete instead. `?class=` filters on class. |
| `GET /api/homecmdb/v1/cis/<ci_id>` | One item, all its relations and its last 200 changes. |
| `GET /api/homecmdb/v1/relationships` | All relations. |
| `GET /api/homecmdb/v1/changes` | Change history, oldest first: `?since=`, `?until=`, `?ci_id=`, `?limit=` (default 1000). When more is left, pass `next` as the next `since`. |
| `GET /api/homecmdb/v1/problems` | Open problems. |

A change only counts once it has held for 10 minutes, so to sync, ask for `since` a quarter of an hour before the `generated` time of your previous call. Times without a time zone are UTC.

## Development

```bash
pip install -r requirements_test.txt
pytest
```

## License

MIT
