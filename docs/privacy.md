# Privacy and security

HomeCMDB is built to stay local and to read only.

## What stays local

- The inventory, problems, history, changes, own values, manuals, invoices, reports and back-ups are stored in your Home Assistant configuration (`.storage/homecmdb.*` and `/config/homecmdb/`).
- Nothing is written to the Home Assistant database except the two sensors (their detailed attributes are excluded from the recorder) and, if switched on, the events.
- To suggest duplicates, HomeCMDB reads (never writes) the history of presence trackers and of one entity per device, once a day. The result stays in memory.
- The network map library is shipped with the integration; the panel loads nothing from the internet.

## What HomeCMDB connects to

| Connection | When | What |
| --- | --- | --- |
| Your router, switches, printers, hypervisor, NAS, Docker host, Portainer, Pi-hole, AdGuard Home, Technitium | Only for the sources you set up | Read-only API calls on your own network |
| Your devices' web servers | Certificate watch (on by default, can be switched off) | Opens a TLS connection to read the certificate of devices with an `https://` web address on your network (addresses on the internet that an integration gives are skipped) |
| An item's own IP addresses | *Rediscover* button in an item's details | Tries a TCP connection on a few common ports (80, 443, 22, ...), sends nothing |
| An item's own private IPv4 address | *Port scan* button of an item that little is known about; also by itself, at most once a week per device, only with the module *Scan ports of little-known devices automatically* (off by default) | Tries a TCP connection on about 45 usual ports, sends nothing and does not log in. Never addresses on the internet or equipment on the provider's side of the router |
| NVD (NIST), CISA KEV, FIRST EPSS | Only with the vulnerability module (off by default) | Product names (manufacturer, model, CPE) and CVE ids. No names, addresses or other details of your devices |
| Container registries (Docker Hub, ghcr.io, Quay, ...) | Only with the module *Newer Docker images* (off by default) | Anonymous requests with the names and tags of your container images. This includes a registry of your own if an image comes from there |
| endoflife.date | Only with the module *End of support* (off by default) | Requests for the release cycles of the products it recognises (e.g. `proxmox-ve`), no versions or device details |
| TP-Link's download site | Only with the module *Firmware at the manufacturer* (off by default) | Requests for the download page of a model and hardware version |
| The AI you chose in Home Assistant | Only when you click *Ask AI* on a problem | A short brief of that one problem: the device's name, class, model, firmware, IP address, host name, what it hangs off, recent changes and earlier problems. The AI can only answer; it gets no tools and cannot change anything. Whether it leaves your network depends on the AI (a local model stays local) |
| An AI app connected through Home Assistant's MCP server (e.g. Claude) | Only when you connect it and ask a question | What the HomeCMDB read-only tools return: problems, and device names, addresses, models and relations. You choose this by connecting the app; see [ai.md](ai.md) |

As with any web request, the servers on the internet in this table also see your public IP address.

## Credentials

Passwords, tokens and API keys for sources are stored in the HomeCMDB config entry, as with any Home Assistant integration, and are included in HomeCMDB back-ups. Keep downloaded back-ups safe. Prefer read-only accounts; HomeCMDB tests the rights of OPNsense and Proxmox VE keys and reports keys that can do more than read (see [sources.md](sources.md#least-privilege-at-a-glance)).

## Who can see what

The HomeCMDB panel and all websocket commands are for administrators only. The dashboard card shows problem titles and device names to every user who can see that dashboard.
