# Settings and modules

Open **Settings → Devices & services → HomeCMDB → Configure**. The texts below are the ones shown in Home Assistant (English); defaults are listed at the end.

## Inventory sources

| Setting | Meaning |
| --- | --- |
| Integrations to leave out | Devices that only come from these integrations are not added to the inventory. |

## Router

Optional: read the ARP table and DHCP leases from your router to find devices Home Assistant does not know, with their IP address and online status. HomeCMDB also works without a router.

| Setting | Meaning |
| --- | --- |
| Router type |  |

## Connections (log in on devices)

Some devices tell more when HomeCMDB may log in (read only): a hypervisor its virtual machines, network cards and passed-through hardware; a switch its ports.

The settings page lists the configured connections and the suggested ones (also shown in the panel).

## Scan schedule

How often HomeCMDB looks by itself. Choose 'Manually' to only scan with the 'Scan now' button in the panel. Less often means less load on the Raspberry Pi; changes in Home Assistant itself (new or renamed devices) are always picked up right away.

| Setting | Meaning |
| --- | --- |
| Discovery (router and wifi) | Reads the router's ARP table and DHCP leases and the wifi access points. |
| Problem checks | Offline devices, new devices, IP address conflicts. Devices count as offline after 15 minutes. |

## Clean up old items

Phones, tablets and watches often use a random (private) MAC address per network. That leaves old items that never come back. Choose what happens to items that have been gone for a while: seen only by the router and no longer online, or removed from Home Assistant.

| Setting | Meaning |
| --- | --- |
| Gone after | After how many days of absence an item counts as old. |
| What to do | Hiding is safe: the item is kept, comes back by itself when it shows up again and can be shown in the panel with 'Show old items'. Forgetting only deletes items you did nothing with (no own values, merges or relations); the rest is hidden. |
| Seen only briefly: gone after | Items the router saw for less than a day (a visitor, or a phone with a new private MAC that could not be tied to a known device) are hidden or forgotten sooner. Items with only a private (random) MAC that have gone away are always forgotten after this time, since phones and watches rarely reuse an old one; items you edited stay. Never = same as other items. |
| Follow devices that change their private MAC | A phone or laptop that picks a new random (private) MAC keeps the same host name. With this on, items with a private MAC and the same specific host name become one item, which keeps the old MACs. Generic names such as iPhone or android never count. Items you merged, split or related yourself are left alone. |

## Modules and disk use

Switch parts of HomeCMDB on or off. Disk use now: …. HomeCMDB writes to disk only when something changes (at most every 30 seconds) and nothing goes to the HA database except two sensors (number of items and open problems, small numbers in the long-term statistics).

• Wifi / access points: reads the device trackers of your mesh or access point integration (e.g. TP-Link Deco, UniFi, FRITZ!Box, MikroTik, Omada) to show which access point and band a device uses. No extra disk use; turn off if the trackers are wrong or you do not need it.
• Zigbee and Z-Wave mesh: shows through which router or coordinator each Zigbee device talks, with link quality. Reads ZHA's own topology scan; with Zigbee2MQTT it asks for a network map every 6 hours over MQTT. No extra disk use. Hue and other bridges do not share their mesh. Z-Wave: the last working route Z-Wave JS knows per device.
• Energy equipment: recognises smart meters, P1 readers, gas/water/heat meters, solar inverters and micro inverters, solar gateways, home batteries and EV chargers from what Home Assistant already knows (any integration). A P1 reader that reports the meter's model, id or DSMR version gets the smart meter as an item of its own; gas meters hang off the electricity meter (M-Bus). No extra disk use.
• Problem detection: offline, new devices, IP conflicts, updates, connections. Small file (problems); keeps your ignores and exceptions.
• Event on new problem: fires homecmdb_problem_opened for automations. Every event is stored in the HA database (recorder) and shows in the logbook; turn off if you do not use it, or exclude the event in the recorder settings.
• Vulnerabilities (CVE): uses the internet, off by default. Searches once a day for known vulnerabilities via the NVD (NIST), with CISA KEV and FIRST EPSS. This product uses the NVD API but is not endorsed or certified by the NVD. Only product names (manufacturer/model, CPE) and CVE numbers leave your network. Cache file (cve) grows with the number of different products, usually under 1 MB.
• Newer Docker images: uses the internet, off by default. Once a day asks the public registry of each container's image (Docker Hub, ghcr.io, Quay, ...) which image its tag points to now, anonymously; only image names leave your network. A HEAD request first (free on Docker Hub); the manifest is only downloaded when the tag moved. Images pinned by digest or built locally are skipped. A newer image shows as *Update available*. Cache file (outdated), a few kB.
• End of support: uses the internet, off by default. Once a day looks up release cycles on endoflife.date (open data) for software and systems it recognises by image, model or name, when the version matches a release cycle. Fills *Expected end of life* (a date entered by hand wins) and shows the release, whether it is still maintained and the latest version; the *End of life* rule then warns.
• Firmware at the manufacturer: uses the internet, off by default. Once a day, for devices that report model, hardware version and firmware but have no update entity in Home Assistant (TP-Link for now, e.g. Easy Smart switches), reads the manufacturer's download page for that model and hardware version and reports a newer firmware as an update, with a link to the page. Only the model name is sent. Other brands can be added as a source in `vendor_firmware.py`.
• Port scan: off by default, no internet. Tries about 45 usual ports of online devices that little is known about, one device at a time and each at most once a week (the next day when nothing answered), and suggests what kind of device it may be. Only private addresses on your own network; nothing is sent and nobody logs in. A firewall, virus scanner or router may report this as a port scan, and devices of visitors can be scanned too. Small file (port_scan). The *Port scan* button of an item works without this module.
• Change history: records per device when the IP (IPv4), MAC, hostname, firmware, class, room, access point, switch port, relations or your own values change. Online state, signal, battery and Zigbee routes are not logged; a new value only counts once it has held for 10 minutes. Own file (changes), at most 3000 lines (a few hundred kB), written only when something changes.
• IP overview: addresses per subnet (DHCP lease, reservation, fixed, router), free blocks and conflicts, in the panel. Calculated on request from what is already known; nothing stored, nothing scanned. Subnets are /24 unless you list others below.
• Certificate watch: once a day (and with Check now) reads the TLS certificate of each device whose web address starts with https:// and warns before it expires. Only connects to your own devices: a web address from an integration that points to the internet (the manufacturer's app or portal of a cloud device) is shown as managed by the manufacturer and not checked; an address you entered yourself is always checked. Nothing stored.
• REST API: lets another application read the CMDB (items, relations, changes since a date, problems) at /api/homecmdb/v1 with a long-lived access token of an administrator. Read-only; nothing stored. Turn off if you do not use it.

Advice for an SD card or small SSD: leave detection on, turn off the event if you do not use it, and set the scan frequency to 5 minutes or more.

| Setting | Meaning |
| --- | --- |
| Wifi / access points |  |
| Zigbee and Z-Wave mesh |  |
| Energy equipment (meters, solar, battery) |  |
| Problem detection |  |
| Event on new problem (for automations) |  |
| Check vulnerabilities (CVE) |  |
| Check for newer Docker images |  |
| Check end of support |  |
| Scan ports of little-known devices automatically | Off by default. See above. |
| NVD API key (optional) | Without a key the NVD allows 5 requests per 30 seconds, so the first check takes longer. Request a free key at nvd.nist.gov/developers/request-an-api-key. |
| Keep change history |  |
| IP overview (per subnet) |  |
| Certificate watch (https devices) |  |
| REST API (read-only, for other applications) | See [API](api.md#rest-api). |
| Subnets for the IP overview (optional) | Comma-separated, e.g. 192.168.0.0/23, 10.0.0.0/16. Leave empty: every address falls in its own /24. |

## Problem rules and history

Choose which rules run, how long something must last before it is a problem and how long the problem history is kept. The history is a small file of its own (at most 2000 lines, written at most once a minute).

| Setting | Meaning |
| --- | --- |
| Rules on |  |
| Offline after | How long a device must be gone before it counts as offline. |
| IP conflict after | Routers keep ARP entries up to 20 minutes; shorter can give false conflicts. |
| Keep history |  |
| Battery low at | A battery at or below this percentage is a warning, at or below a quarter of it an error. Devices with only a 'battery low' flag count when it is on. |
| Warranty / end of life warning | How many days before the warranty date (entered per device in the panel) it becomes a warning, and how long after it the expired warranty stays as info. The same number of days is used before an expected end of life. |
| Certificate warning | How many days before a TLS certificate expires it becomes a warning. An expired certificate is an error (a warning when self-signed). |
| Sleepy devices offline after | Devices with a battery and Zigbee end devices often check in only every few hours, and some integrations then mark them unavailable. They count as offline only after this. HomeCMDB also learns per device: one that came back by itself after being away gets 1.5 times that time (at most a day is learned). |

## Back-up and weekly report

Back-up: one zip file in /config/homecmdb/backups with everything HomeCMDB keeps (your edits, merges, manual devices and relations, ignores and exceptions, history, changes), the settings of HomeCMDB and, if you want, the uploaded manuals and invoices. The settings include passwords and API keys of your connections: keep a downloaded back-up safe. Automatic back-ups are made at night; make one by hand, download or restore in the panel (Report & back-up). The /config folder is also in Home Assistant's own backups.

Weekly report: on the chosen day and hour a summary of the past week (new and gone devices, changes, problems, warranty, batteries, certificates, vulnerabilities, last back-up). Always visible in the panel and fired as event homecmdb_weekly_report with the counts (for your own automations, e.g. a phone notification); optionally also as a Home Assistant notification.

| Setting | Meaning |
| --- | --- |
| Automatic back-up |  |
| Keep back-ups |  |
| Include manuals and invoices |  |
| Weekly report |  |
| Day of the report |  |
| Hour of the report |  |
| Show the report as a notification |  |

### Connection: Proxmox VE

Use an API token with read-only rights:
1. Datacenter > Permissions > Users > Add: user 'homecmdb', realm 'Proxmox VE authentication server' (pve). No password needed.
2. Datacenter > Permissions > API Tokens > Add: user homecmdb@pve, token id e.g. 'homecmdb'. Leave 'Privilege Separation' on. Copy the secret (shown once).
3. Datacenter > Permissions > Add > User Permission: path '/', user homecmdb@pve, role 'PVEAuditor', Propagate on.
4. Datacenter > Permissions > Add > API Token Permission: path '/', token homecmdb@pve!homecmdb, role 'PVEAuditor', Propagate on. (With privilege separation the token gets only what both the user and the token may do, so both lines are needed.)

PVEAuditor can only read (.Audit rights). If the token can do more, HomeCMDB reports it.

### Connection: TP-Link Easy Smart switch

For TL-SG105E, TL-SG108E, TL-SG116E, TL-SG1016DE and similar. These switches have no read-only user, so HomeCMDB logs in with the admin account, reads the system page and the port status, and logs out right away (the switch allows one session at a time).

These switches do not show which device is on which port; HomeCMDB shows per port whether a cable is connected and at what speed. Link devices to the switch by hand in the panel.

The web interface uses plain HTTP: the password crosses your network unencrypted.

### Connection: Pi-hole

For Pi-hole 6 or newer. HomeCMDB reads the network table (devices that ask Pi-hole for DNS, with MAC, IPv4 and IPv6 addresses and host names) and logs out again. Use an app password (Settings, Web interface / API, Configure app password); leave empty if your Pi-hole has no password. Pi-hole has no read-only login.

With a router connection the router decides whether a device is online; Pi-hole only adds addresses (such as IPv6) and devices the router does not show.

### Connection: AdGuard Home

For AdGuard Home. HomeCMDB reads the DHCP leases and reservations (MAC, address, host name) when AdGuard Home is your DHCP server, and the host names it found for addresses. Without its DHCP server AdGuard Home does not share MAC addresses: it then only adds names to devices that are already known. Use the user name and password of the web interface; leave both empty if it has no login. AdGuard Home has no read-only login.

With a router connection the router decides whether a device is online; without one, a device counts as online while its lease runs.

### Connection: Technitium DNS Server

For Technitium DNS Server. HomeCMDB reads the DHCP leases (MAC, address, host name). This only helps when Technitium is your DHCP server.

Make a separate user in Administration, Users and give it only View on DhcpServer in Administration, Permissions. Then create an API token for that user (Administration, Sessions). HomeCMDB warns when the token can also change things.

With a router connection the router decides whether a device is online; without one, a device counts as online while its lease runs.

### Connection: openmediavault

Address, user and password of an openmediavault administrator. The NAS's CI (found by MAC, IP or host name, else made) gets the version, its file systems (size and how full) and pending package updates. Each disk becomes a hardware CI (vendor, model, serial number, size, SMART health) that is part of the NAS. Each shared folder becomes a service CI running on the NAS, with its path, file system, how it is shared (SMB, NFS), guest access, read-only and NFS clients. A file system at 90% or more is a warning (95%: an error), and a disk whose SMART health is not good is an error (*Storage problem*). Proxmox VE connections add the host's physical disks the same way (part of the host, with SMART health and, for SSDs, the life left; 10% or less is a warning); the PVEAuditor role (Sys.Audit) is enough.

### Connection: Synology DSM

Address (https on port 5001 when nothing else is given), user and password of a DSM account in the *administrators* group. Give that account *No access* to every shared folder and *Deny* for every application: DSM still shows it the storage information, and HomeCMDB reports an account that can open files. 2-step verification is not supported, so exempt the account from it.

The result is the same as for openmediavault: drives are part of the NAS, volumes are file systems with their RAID type, shared folders are services running on the NAS. A volume that is degraded or crashed, a drive whose health is not normal or that passed DSM's limit for bad sectors or life left is a *Storage problem*. Virtual machines (Virtual Machine Manager) run on the NAS, and containers (Container Manager) run on *Docker (<name>)* on the NAS, unless a Docker or Portainer connection already covers this NAS.

### Connection: TrueNAS

Address (https), an API key and, only when TrueNAS does not accept the key alone, the name of the user it belongs to. HomeCMDB uses the WebSocket API when the NAS has it (25.04 and newer) and the REST API otherwise (CORE, SCALE up to 24.10).

Drives are part of the NAS. Pools (and the boot pool) are file systems with their RAID layout; how full a pool is comes from its root dataset, as in the TrueNAS web interface. The health of a drive is its state in the pool when that is bad (for example `FAULTED`), else an active SMART alert, else its last SMART test (TrueNAS 25.10 and newer have no test results). A degraded pool and an unhealthy drive are a *Storage problem*. Virtual machines, LXC containers and jails run on the NAS. The containers of apps run on *Docker (<name>)* on the NAS, one application per app, unless a Docker or Portainer connection already covers this NAS; an app that is stopped has no containers. Apps with a newer version count as package updates.

### Connection: Unraid

Address and an API key with the role *Viewer*. Unraid 7.2 or newer. The address is https unless you write `http://`; use that when SSL is off under *Management Access* (the key then crosses your network unencrypted). HomeCMDB follows Unraid's redirect to its own `myunraid.net` certificate name, and no redirect to any other host.

Drives (parity, data, pools, boot device) are part of the server. The array is one file system, and so is each pool. Data drives are not listed as file systems of their own: Unraid fills them one by one, so a full one is normal while the array has space. The health of a drive is its state in the array (for example disabled or missing); HomeCMDB does not read SMART, because on Unraid that wakes sleeping drives. A disabled, wrong or missing drive is a *Storage problem*. Shares are services on the server; the API does not tell whether they are shared over SMB or NFS. Virtual machines run on the server. Containers run on *Docker (<name>)* on the server, unless a Docker or Portainer connection already covers it. Containers with a newer image count as package updates. Updates of Unraid itself are not in the API.

### Connection: QNAP

Address, user and password. On QTS or QuTS hero 5.1 and newer an ordinary account with the delegated role *System Monitoring* is enough; older versions need an administrator. The address is https on port 443 unless you write otherwise, for example `http://192.168.1.10:8080` (the password then crosses your network unencrypted). 2-step verification must be off for this account.

Drives are part of the NAS, volumes are file systems, shared folders are services on the NAS. A drive whose health is not good and a volume that is degraded are a *Storage problem*. The state of the volumes comes from a separate call that not every account may use; when it is refused, a degraded volume is not noticed here. The API does not tell whether a folder is shared over SMB or NFS. Containers and virtual machines are not read, because QNAP has no documented API for the current Container Station and Virtualization Station; use a Docker host or Portainer connection for containers.

### Connection: Docker host

The Docker Engine API of one host, through a read-only proxy (for example `tecnativa/docker-socket-proxy` with `CONTAINERS=1` and `INFO=1`). Address: `host:2375` (http when no scheme is given). Each container becomes a CI that runs on *Docker (<host>)*, which runs on the machine with that address (the CI with that IP, host name or web address, else one is made). Containers of one Compose project are part of an application CI with the project's name. A CI whose web address is that machine with a port a container publishes (for example an app's Home Assistant integration) runs on that container. Containers on a macvlan network with their own MAC are linked to what the network sees under that MAC.

### Connection: Portainer

Address (`host:9443`, https when no scheme is given) and an access token. Same result as a Docker host connection, for every Docker environment in Portainer; environments on the Docker socket run on the Portainer machine, agents on the agent's address. Portainer itself becomes an application CI.

### Connection: Network printer (SNMP)

Address, SNMP version and community or v3 user, as for the SNMP switch. The printer's CI (found by MAC, IP or host name, else made) gets model, serial number, page counter, status and its supplies. A supply at or below 10% gives the problem *Printer supply low* (an error at 0%); it is also in the weekly report next to low batteries.

## Defaults

Units: `interval` in seconds, `*_grace` in minutes, `*_days` in days, `battery_threshold` in %, `report_day` 0 = Monday.

| Option | Default |
| --- | --- |
| `interval` | 300 |
| `stale_days` | 30 |
| `transient_days` | 1 |
| `cert_days` | 30 |
| `offline_grace` | 15 |
| `sleepy_grace` | 720 |
| `conflict_grace` | 20 |
| `history_days` | 90 |
| `battery_threshold` | 20 |
| `warranty_days` | 30 |
| `change_days` | 180 |
| `backup_days` | 7 |
| `backup_keep` | 8 |
| `report_day` | 0 |
| `report_hour` | 8 |
