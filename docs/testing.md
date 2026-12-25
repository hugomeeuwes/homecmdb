# How HomeCMDB was built and what is tested

## Built with AI

HomeCMDB was built with AI. The code, tests and documentation were written by Claude (Anthropic), working in small steps on requests and feedback from the maintainer, who runs it in their own Home Assistant and reported what did and did not work. Every change went through a pull request with automated tests and Home Assistant's `hassfest` check before it was merged.

That has two consequences you should know about:

- The code has not been reviewed line by line by an experienced Home Assistant developer. Bug reports and reviews are very welcome.
- Many adapters were added so HomeCMDB is useful on other networks than the one it was built on. They are written from the public documentation and API of each product and tested against simulated responses, but nobody has run them against the real device yet (see below).

HomeCMDB only reads from your devices, never changes them (see [Sources and permissions](sources.md)), so an untested adapter should at worst show wrong or missing data, or an error in the log.

## Test status

**Tested in a real installation** means it ran in the maintainer's own Home Assistant (Raspberry Pi, about 100 devices, Home Assistant OS) against the real device, and the result was checked by hand. That is one home and one version of each product; other versions or setups may behave differently.

**Automated tests only** means the code is covered by the test suite (`pytest`, with simulated devices and API responses), but has not been used against the real thing.

### Tested in a real installation

| Area | What was checked |
| --- | --- |
| Inventory from Home Assistant | Devices, entities, areas from the registries; classes; live updates |
| Panel and dashboard | List, filters, details, editing fields, problems |
| Merging duplicates | Automatic merges on MAC and other identifiers, manual merge and split |
| Network map | Map with filters and sub-views (the arrangements of 0.62 not yet, see below) |
| OPNsense router adapter | ARP table, DHCP leases, a separate API user with limited rights and the privilege test |
| TP-Link Deco | Through the `tplink_deco` Home Assistant integration: access point, band and network per client |
| TP-Link Easy Smart switches | Login (including the newer firmware with a session cookie), ports and link state |
| Proxmox VE | API token with *PVEAuditor*, VMs, passthrough network cards, host network cards |
| openmediavault | Login, storage, disks (including a virtual disk), updates, shares |
| Docker host | Containers through a read-only `docker-socket-proxy` on openmediavault |
| Zigbee mesh | Mesh on the map |
| Smart meter | Brand and type of a DSMR meter read through a USB P1 cable |
| Vulnerabilities (NVD/CVE) | Product matching and checks against the NVD, with and without API key |

### Automated tests only

| Area | Notes |
| --- | --- |
| Clearer names (0.75) | Rules replayed on a read-only copy of a real inventory; the version itself has not run in a real installation |
| pfSense router adapter | Through the REST API package; built from its published API description, not tried on a real pfSense |
| OpenWrt router adapter | Including the read-only ACL in [Sources](sources.md#openwrt-read-only-user) |
| OPNsense extras | Unbound/dnsmasq host overrides, IPv6 neighbours (NDP), WAN/internet status, firmware updates |
| Wifi through other Home Assistant integrations | Ubiquiti UniFi, AVM FRITZ!Box, devolo, MikroTik, TP-Link Omada and every other integration with router trackers; for Omada the access point comes from the integration's own lists |
| Managed switches over SNMP | Tested against a simulated SNMP agent (all SNMP v3 security levels), not a real switch |
| Network printers over SNMP | Supplies, page counter, status |
| Pi-hole 6 | Network table |
| AdGuard Home, Technitium DNS Server | DHCP leases, host names |
| Duplicate suggestions from set-up addresses, Zigbee addresses, containers and disks | New in 0.56 |
| File systems as items of their own | New in 0.57 |
| VM and container status | Running or stopped, from the connections or from Home Assistant entities |
| Synology NAS | Written from Synology's API guides (login, File Station, Virtual Machine Manager) and, for storage, packages and containers, from open-source clients of the undocumented API; simulated answers only |
| TrueNAS | Written from the TrueNAS API documentation: JSON-RPC over WebSocket (25.04 and newer) and REST (CORE, SCALE up to 24.10); simulated answers only |
| Unraid | Written from the Unraid API documentation (keys and roles) and, for the fields, an open-source client of the API; simulated answers only |
| QNAP | Written from QNAP's login documentation and, for the rest, the open-source client that Home Assistant's QNAP integration uses (the calls themselves are undocumented); simulated answers only |
| Portainer | And Docker on Synology, TrueNAS SCALE or Unraid through a socket proxy or Portainer |
| Proxmox extras | Disks with SMART and wear, apt updates |
| Z-Wave mesh | Routes from Z-Wave JS |
| Thread and Matter | Thread networks and border routers |
| Energy devices | Other meters and energy devices than the DSMR meter above |
| Home batteries | Simulated entities of HomeWizard, Enphase, Powerwall, GoodWe, Fronius, Sofar, Indevolt and Marstek, made from their source code or documentation; never seen with a real battery (new in 0.63) |
| UPS, more EV chargers, inverters and meter readers | Simulated entities of NUT, APC UPS Daemon, IOmeter and others, made from their source code (new in 0.67) |
| Docker image updates and end of life | Container registries and endoflife.date |
| Purchase, warranty and documents | Fields, manual and invoice upload |
| IP overview and certificates | IP addresses per subnet, certificate expiry |
| Weekly report and back-ups | Including restoring a back-up |
| Change history | |
| Services | Business services and dependencies (new in 0.49), the four states (new in 0.60) |
| Recommended relations when adding one by hand | New in 0.61 |
| Deleting an item that is gone | New in 0.59 |
| Devices on the provider's side of the router | Marked as provider network, not reported as new (new in 0.55) |
| Ask AI and the MCP tools | Analysis through an AI set up in Home Assistant, tools for Claude through Home Assistant's MCP server |
| REST API | `/api/homecmdb/v1` |
| Last seen, Rediscover, private MAC bundling, cloud certificates | New in 0.53 |
| Map icons, own icons, firmware lookup at TP-Link | New in 0.55 |
| Port scan of little-known devices | Open ports and what they point to, made from the usual port numbers (new in 0.79) |
| IP address handed out again | Matching by MAC address instead of IP address, the DHCP lease as owner, the notice, deleting old items the router still lists (new in 0.80 and 0.81) |
| Map arrangements, grouping per room/class/service, folding a branch | New in 0.62 |

If you use HomeCMDB with one of the areas in the second table, please report whether it works, also when it does: that is how it moves to the first table.

## Running the tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt ruff
ruff check custom_components tests
pytest
```

This needs Python 3.14. The tests run on every pull request against the oldest supported and the newest Home Assistant, together with `hassfest` and the checks of the Marketplace catalog (GitHub Actions).
