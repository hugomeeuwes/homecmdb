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
- Keeps CIs whose HA device was removed, flagged as no longer present.
- Exposes a sensor with the number of CIs and a websocket command `homecmdb/inventory` for the upcoming panel.
- Options: leave out devices from chosen integrations.
- Optional router adapter (v0.2): reads the ARP table and DHCP leases from your router every minute. Adds IP addresses, hostname, online status and last-seen time to known devices, and adds devices that HA does not know as CIs of class `unknown`. Network-only devices are kept across restarts and merged into the HA device when HA later learns the same MAC.

## Router adapters

HomeCMDB works without a router adapter. Configure one under the integration's options, *Router*.

| Router | Notes |
| --- | --- |
| OPNsense | REST API with key and secret. Read-only privileges needed: *Lobby: Dashboard*, *Diagnostics: ARP Table* and the leases page of your DHCP server (ISC DHCPv4, Kea DHCPv4 or Dnsmasq; whichever exists is used). |

To add another router, subclass `RouterAdapter` in `custom_components/homecmdb/adapters/` (implement `options_schema`, `async_get_router_info` and `async_get_clients`) and register it in `ADAPTERS`.

## Development

```bash
pip install -r requirements_test.txt
pytest
```

## License

MIT
