# HomeCMDB

A configuration management database (CMDB) for your home network, as a Home Assistant integration. Think ServiceNow ITOM, but for the house: one inventory of every device and service, with relations between them.

**Status:** early development (v0.1.0). Requires Home Assistant 2026.11 or newer, installed through the Marketplace.

## What v0.1 does

- Builds an inventory of configuration items (CIs) automatically from the Home Assistant device, entity, area, floor and label registries.
- Classifies each CI (network device, IoT device, media device, client, application, operating system, service, hardware) from its integration and entities.
- Records interfaces (MAC, Zigbee, Bluetooth), area, floor, labels, firmware, serial number and the device's web interface.
- Derives capabilities (firmware update, restart, presence, battery, camera).
- Creates `connected_to` relations from HA's `via_device` links (for example a Zigbee lamp via its coordinator).
- Keeps a stable CI id, first-seen date and manual overrides; manual values always win over HA.
- Keeps CIs whose HA device was removed, flagged as no longer present.
- Exposes a sensor with the number of CIs and a websocket command `homecmdb/inventory` for the upcoming panel.
- Options: leave out devices from chosen integrations.

## Development

```bash
pip install -r requirements_test.txt
pytest
```

## License

MIT
