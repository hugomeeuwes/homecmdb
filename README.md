# HomeCMDB

A configuration management database (CMDB) for your home network, as a Home Assistant integration. Think of the tools IT departments use to manage their systems, but for the house: one inventory of every device, VM and service, how they hang together, and what needs attention.

HomeCMDB builds the inventory from what Home Assistant already knows, adds what your router, mesh wifi and other systems see, and keeps it up to date by itself. Everything runs locally; HomeCMDB sends nothing to the internet unless you switch on a module that says so or ask an AI.

> **Early version (0.x).** HomeCMDB works in the maintainer's own home, but many adapters have not been used on real hardware yet and details may still change between versions. See [what is tested](docs/testing.md).

## Highlights

- **One inventory** of configuration items (CIs) from the HA device registry, your router, wifi system and optional logins (Proxmox VE, openmediavault, Docker, Portainer, switches, printers, Pi-hole, AdGuard Home, Technitium). The same device seen by several integrations becomes one item.
- **Relations and a network map**: router → mesh nodes and switches → devices, Zigbee and Thread meshes, host → hypervisor → VMs → apps. Arrange it as clusters or as a tree, and group it per room, class, subnet or service.
- **Services**: say what your household uses (Photos, Internet, Heating) and what it depends on, and see whether it works, needs attention, is limited or is disrupted.
- **Problems with priorities**: offline (with a longer grace for sleepy battery devices), IP conflicts, updates, low batteries, expiring certificates and warranties, known vulnerabilities (optional). Ignore once, add exceptions (also on a schedule or HA state) and plan maintenance windows.
- **Suggestions**: devices that a Home Assistant integration or a HomeCMDB connection could tell more about, and possible duplicates.
- **Investigate**: a checklist per problem, an analysis by any AI you set up in Home Assistant, a copy button for any AI chat, and read-only tools for Claude and other AI apps through Home Assistant's MCP server.
- **Housekeeping**: new devices apart, devices with changing private MAC addresses followed, brief visitors cleaned up, change history, IP overview per subnet, purchase/warranty/manuals per device, Excel/CSV export, weekly report and back-ups.
- **Generic**: no rules tied to one brand or one network. Adapters for routers, wifi systems and devices are small classes you can add.

See [docs/features.md](docs/features.md) for the full list.

## Requirements

- Home Assistant **2026.11** or newer.
- An admin user for the HomeCMDB panel (the dashboard card works for every user).
- Optional: a router, wifi system or device that HomeCMDB can read (see [docs/sources.md](docs/sources.md)).

<!-- ha-marketplace:exclude-start -->
## Installation

### Marketplace

[![Open HomeCMDB in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=hugomeeuwes&repository=homecmdb&category=integration)

Use the button, or do it by hand:

1. In Home Assistant, open **Settings → Marketplace**.
2. Search for **HomeCMDB**. Not found? Choose **Add from link** and enter `hugomeeuwes/homecmdb` (Home Assistant asks you to connect a GitHub account for this).
3. Install it. Home Assistant asks for a restart when one is needed.
4. Add the integration:

[![Add the HomeCMDB integration to your Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homecmdb)

### Manual

Copy `custom_components/homecmdb` from the [latest release](https://github.com/hugomeeuwes/homecmdb/releases/latest) into `/config/custom_components/`, restart Home Assistant and add the integration.

For a private copy of the repository, see [docs/private-install.md](docs/private-install.md).
<!-- ha-marketplace:exclude-end -->

After an update: restart Home Assistant and reload the browser (Ctrl+Shift+R) so the panel loads the new version.

## Getting started

1. Add the integration (**Settings → Devices & services → Add integration → HomeCMDB**). The inventory fills right away from Home Assistant's registries; a **HomeCMDB** page appears in the sidebar.
2. Optional: **Configure → Router** to read the ARP table and DHCP leases (IP addresses, online status, devices HA does not know).
3. Optional: **Configure → Connections** to log in, read only, on Proxmox VE, openmediavault, Docker, Portainer, switches, printers, Pi-hole, AdGuard Home or Technitium. The panel suggests where that helps.
4. **Configure → Modules and disk use** to switch parts on or off, with the disk use of each.
5. Add the card `custom:homecmdb-card` to a dashboard for problems and updates at a glance.

## Documentation

| Topic | |
| --- | --- |
| [Features](docs/features.md) | Everything HomeCMDB does, per area |
| [Sources and permissions](docs/sources.md) | Router adapters, connections, wifi systems, the least rights each needs, and how to add an adapter |
| [Settings and modules](docs/settings.md) | Every option, defaults, disk and network use |
| [API](docs/api.md) | Sensors, events, websocket commands, HTTP endpoints, REST API and the dashboard card |
| [AI assistants](docs/ai.md) | Ask AI, Copy for Claude, and connecting Claude through Home Assistant's MCP server |
| [Privacy](docs/privacy.md) | What stays local and what can leave your network |
| [Built with AI, test status](docs/testing.md) | How HomeCMDB was made, and which parts were tested in a real installation |

## Privacy in short

HomeCMDB only reads. It talks to your own devices (router, switches, hypervisor, certificates of your devices) and to Home Assistant. Data only leaves your network when you choose so. Four modules, all off by default, look things up on the internet: vulnerabilities (product names to the NVD), newer Docker images (image names to their registries), end of support (endoflife.date) and firmware at the manufacturer (model name to TP-Link). *Ask AI* sends a short description of one problem to the AI you chose. Details in [docs/privacy.md](docs/privacy.md).

## REST API

Other applications can read the CMDB (items, relations, changes since a date, problems) at `/api/homecmdb/v1` with a long-lived access token of an administrator. See [docs/api.md](docs/api.md#rest-api).

## Built with AI

HomeCMDB was built with AI: the code, tests and documentation were written by Claude (Anthropic) on the maintainer's requests and feedback, and the maintainer runs it in their own Home Assistant. Not every part has been used on real hardware yet. Inventory, panel, network map, OPNsense, TP-Link Deco and Easy Smart switches, Proxmox VE, openmediavault, Docker, the Zigbee mesh, a DSMR smart meter and the vulnerability check were tested in a real installation. Other adapters, such as OpenWrt, UniFi, FRITZ!Box, MikroTik, SNMP switches and printers, Pi-hole, Portainer, QNAP, Synology, TrueNAS, Unraid and Z-Wave, were added so HomeCMDB works on more networks and are so far covered by automated tests only. See [docs/testing.md](docs/testing.md) for the full list; reports of what works on your network are welcome.

<!-- ha-marketplace:exclude-start -->
## Development

The tests need Python 3.14.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt ruff
ruff check custom_components tests
pytest
```

The panel is plain JavaScript without a build step (`custom_components/homecmdb/frontend/`). The network map uses [Cytoscape.js](https://js.cytoscape.org/) (MIT), shipped in `frontend/vendor`.

Contributions of adapters for other routers, switches and wifi systems are welcome; see [docs/sources.md](docs/sources.md#adding-an-adapter).
<!-- ha-marketplace:exclude-end -->

## License

[MIT](LICENSE). HomeCMDB includes work of others under their own licenses, such as Cytoscape.js, Material Design Icons and a table of Dutch smart meters: see [third-party notices](custom_components/homecmdb/THIRD_PARTY_NOTICES.md).
