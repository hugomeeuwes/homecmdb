# Sources and permissions

HomeCMDB always reads Home Assistant's own registries (devices, entities, areas, floors, labels). Everything below is optional and adds what Home Assistant does not know. All sources are read only: HomeCMDB never changes anything on a router, switch or hypervisor.

The lists below show what is supported at the time of writing; the integration's settings always list the adapters of the installed version.

## Router adapters

HomeCMDB works without a router adapter. Configure one under the integration's options, *Router*.

| Router | Notes |
| --- | --- |
| OPNsense | REST API with key and secret. Make a separate user (System → Access → Users, scrambled password, no login shell) with only these privileges: *Lobby: Dashboard*, *Diagnostics: ARP Table* and the leases page of your DHCP server (*Status: DHCP leases*, from 26.1 *Services: ISC DHCPv4: Leases*; *Services: DHCP: Kea(v4)*; or *Services: Dnsmasq DNS/DHCP: Settings*). Then create an API key for that user. Optional, for the internet connection: *Status: Interfaces* (WAN address and link) and *System: Gateways* (gateway online, delay, packet loss; this page can also edit gateways, HomeCMDB only reads its status). Optional, for better host names: *Services: Unbound DNS: Edit Host and Domain Override* (Unbound host overrides) or *Services: Dnsmasq DNS/DHCP: Settings* (dnsmasq hosts); a name you entered there beats the name a device gave DHCP. OPNsense has no read-only variant of these pages; HomeCMDB only reads them. A root key works, but HomeCMDB will advise against it. |
| OpenWrt | ubus over HTTP, the API LuCI uses (needs `rpcd-mod-luci` and `rpcd-mod-file`, included with LuCI). Reads hosts, DHCPv4/v6 leases, static leases, the ARP table and the wifi clients of the router's own radios. Root works, but a read-only user is better (see below); rights to change settings are reported. |
| pfSense | The community package [pfSense-pkg-RESTAPI](https://pfrest.org/) (version 2), because pfSense has no REST API of its own. Make a separate user with only the privileges `api-v2-system-version-get`, `api-v2-diagnostics-arp-table-get`, `api-v2-status-dhcp-server-leases-get`, and create an API key as that user. Optional, for the host name and the internet connection: `api-v2-system-hostname-get`, `api-v2-status-interfaces-get`, `api-v2-status-gateways-get`. If nothing else writes through the package, also turn on its *Read Only* option. Reads ISC and Kea leases. |

### OpenWrt read-only user

On the router, create `/usr/share/rpcd/acl.d/homecmdb.json`:

```json
{
  "homecmdb": {
    "description": "HomeCMDB read-only access",
    "read": {
      "ubus": {
        "system": [
          "board"
        ],
        "luci-rpc": [
          "getDHCPLeases",
          "getHostHints"
        ],
        "iwinfo": [
          "devices",
          "assoclist"
        ],
        "file": [
          "read"
        ],
        "uci": [
          "get"
        ]
      },
      "file": {
        "/proc/net/arp": [
          "read"
        ]
      },
      "uci": [
        "dhcp"
      ]
    }
  }
}
```

Then add a login that only gets this ACL, and restart rpcd:

```sh
uci add rpcd login
uci set rpcd.@login[-1].username='homecmdb'
uci set rpcd.@login[-1].password="$(uhttpd -m 'your password')"
uci add_list rpcd.@login[-1].read='homecmdb'
uci commit rpcd
service rpcd restart
```

In HomeCMDB pick router *OpenWrt* with user `homecmdb` and that password. The privilege test shows which calls work.

## Connections

| Device | Notes |
| --- | --- |
| Proxmox VE | API token (`user@pve!token`). Make a user `homecmdb@pve`, an API token for it (privilege separation on), and give both the user and the token the role *PVEAuditor* on `/` (with privilege separation a token only gets what both may do). Only `.Audit` rights: it can read, never change. |
| TP-Link Easy Smart switch | Web interface login (admin; these switches have no read-only user). HomeCMDB logs out after each read. Plain HTTP: use on a trusted network only. |
| openmediavault | Admin login of the web interface (openmediavault has no read-only administrator; HomeCMDB only calls read methods and logs out after each read). Reads version, pending package updates, disks with SMART health and file systems with how full they are, and the shared folders with their SMB/NFS shares. |
| Synology (DSM 6 and 7) | Account that is a member of *administrators* (DSM shows storage to nobody else), with *No access* to every shared folder and *Deny* for every application, exempt from 2-step verification. Reads the model, DSM version, drives with health and SSD life left, volumes with RAID type and how full they are, shared folders, waiting DSM and package updates (the NAS asks Synology's servers at most twice a day), virtual machines (Virtual Machine Manager) and containers (Container Manager). Logs out after each read. |
| TrueNAS (SCALE / Community Edition and CORE) | API key, https only (TrueNAS revokes a key that is sent over http). **25.04 and newer**: a key of a user with the role *Readonly Admin* (Credentials → Users: *TrueNAS Access*, *Readonly Admin*; then *View API Keys*), over the JSON-RPC WebSocket API. **CORE and SCALE up to 24.10**: the REST API, whose keys always have full rights; HomeCMDB only calls read methods. Reads version and updates (TrueNAS asks its update server at most twice a day), drives with their state in the pool and SMART result, pools with RAID layout, state and how full they are, SMB and NFS shares, virtual machines, LXC containers, jails (CORE) and the containers of apps. |
| Unraid (7.2 and newer) | API key with the role *Viewer* (Settings → Management Access → API Keys). Over the GraphQL API of Unraid. Reads the version, the array, pools and drives with their state and how full they are, shares, virtual machines and containers with waiting image updates. Never reads SMART or temperatures, because that wakes sleeping drives. |
| QNAP (QTS and QuTS hero) | Account with the delegated role *System Monitoring* (Control Panel → Privilege → Delegated Administration, 5.1 and newer), without 2-step verification; older versions need an administrator. Reads the model, version and firmware update (at most twice a day), drives with health, volumes with how full they are and shared folders. Logs out after each read. |
| Docker host | The Docker Engine API through a read-only proxy, never the socket itself (that is root on the host). For example `tecnativa/docker-socket-proxy` with `CONTAINERS=1`, `INFO=1` and `POST=0` (default) on port 2375. Reads containers (image, version, state, published ports, Compose project) and the engine version. HomeCMDB checks whether writes get through (by starting a container that does not exist) and reports it. |
| NAS with Docker (Synology Container Manager, TrueNAS SCALE apps, Unraid, OMV compose) | These all run Docker: use a *Docker host* connection to a read-only socket proxy running on the NAS, or Portainer. When the NAS is connected itself as well and reports its containers, the Docker or Portainer connection wins, so nothing is listed twice. |
| Portainer | Access token (My account → Access tokens) of a user with as few rights as possible. Reads every Docker environment (socket, agent, Edge agent). An administrator token is reported. |
| Network printer (SNMP) | Any network printer with the standard Printer-MIB (HP, Brother, Canon, Epson, Xerox, Kyocera, Ricoh, Lexmark, ...). Reads model, serial number, page counter, status and the level of each supply (toner, ink, drum, waste toner); a supply at or below 10% is reported (rule *Printer supply low*). Same login options as the SNMP switch: a read-only community, or SNMP v3 where the printer supports it. |
| Managed switch (SNMP) | Any switch that speaks SNMP v2c or v3 (Cisco, HPE/Aruba, Netgear, TP-Link JetStream/Omada, Zyxel, D-Link, MikroTik, UniFi, ...). Reads IF-MIB (ports, state, speed), BRIDGE-MIB / Q-BRIDGE-MIB (which MAC was learned on which port, so devices are placed on their port) and LLDP-MIB (the neighbour on each port, when LLDP is on). Use a read-only community, or better an SNMP v3 user with a read-only view, SHA-2 authentication and AES privacy. Supported: v3 authentication MD5, SHA-1, SHA-224/256/384/512; privacy AES-128. No extra Python packages. |
| Pi-hole 6 | App password (Settings → Web interface / API → app password), or none if Pi-hole has no password. Reads the network table (MAC, IPv4/IPv6, host names) and logs out after each read. Pi-hole has no read-only login. |
| AdGuard Home | User name and password of the web interface (it has no read-only login). Reads the DHCP leases and reservations when AdGuard Home is the DHCP server, and the host names it found for addresses. Without its DHCP server it shares no MAC addresses, so it then only names devices that are already known. |
| Technitium DNS Server | API token of a separate user with only *View* on *DhcpServer*. Reads the DHCP leases (MAC, address, host name), so it only helps when Technitium is the DHCP server. |

HomeCMDB also suggests Home Assistant integrations for network devices: devices Home Assistant discovered (DHCP, zeroconf, SSDP) but that were not added, and devices whose MAC prefix or host name matches the DHCP matcher of an integration that is not set up yet. These suggestions are shown in the panel and can be ignored like any other.

## Wifi sources

HomeCMDB also reads mesh wifi and access point systems through the Home Assistant integration you already use for them. Nothing to configure: when the integration is set up, each client gets its access point, band (2.4/5/6 GHz), wired or wireless, and network (main, guest, ...), plus a *connected to* relation to its access point. Satellites are linked to the main node. Exclude the integration under *Sources* to turn this off.

| System | Integration | Notes |
| --- | --- | --- |
| TP-Link Deco | [ha-tplink-deco](https://github.com/amosyuen/ha-tplink-deco) (`tplink_deco`, custom) | Uses the device trackers it creates for Decos and clients. |
| Ubiquiti UniFi | UniFi Network (`unifi`) | Access point (`ap_mac`), band, SSID, guest; wired clients. |
| AVM FRITZ!Box | FRITZ!Box Tools (`fritz`) | Box or repeater a client is on (mesh), LAN/WLAN, SSID. |
| TP-Link Omada | TP-Link Omada (`tplink_omada`) | Access point, SSID and band of every wifi client, also when its trackers are switched off. Wired clients: add the switch over SNMP (*Connections*, managed switch) to see the port each device is on. No login on the controller by HomeCMDB itself. |
| devolo | devolo Home Network (`devolo_home_network`) | The adapter a client is on, band, main or guest. |
| Any other router or access point integration, for example MikroTik, ASUSWRT, AsusRouter, Netgear, Keenetic, Huawei LTE, Ruckus, Vodafone Station, Freebox, Swisscom, Sky Hub, Meraki, OpenWrt (luci, ubus), Fing, Nmap Tracker | core or custom | MAC, IP, host name and online, also without a router adapter. SSID, band and wired or wireless when the trackers say so. The access point is not known. |

The last row is not a fixed list: HomeCMDB reads every integration whose `device_tracker` entities have source type `router` and a MAC address. Two limits: trackers that are switched off in Home Assistant (many integrations add them switched off) cannot be read, so switch on the ones you want; and old scanners set up in `configuration.yaml` (DD-WRT, Tomato, Cisco IOS and others) do not share a MAC address, so use SNMP or an integration with a set-up screen for those.

A brand that names the access point can be added: subclass `TrackerSource` (or `WifiSource` for something else) in `custom_components/homecmdb/wifi.py` and register it in `WIFI_SOURCES`. A device that one of these integrations only created to hang a client's tracker on is classified as the client it is, not as a router.

## Least privilege at a glance

| Source | What HomeCMDB needs | Checked by HomeCMDB |
| --- | --- | --- |
| OPNsense | API key of a separate user with only the dashboard, ARP table and DHCP leases pages | Yes: a privilege test when saving, and a daily check that reports a key with more rights than needed |
| OpenWrt | rpcd login with a read-only ACL (system board, luci-rpc leases and host hints, /proc/net/arp, iwinfo, uci get dhcp) | Yes: a privilege test per call when saving, and a daily check that reports rights to change settings, run commands or reboot |
| pfSense | API key of a separate user with only the read privileges for version, ARP table and DHCP leases | Yes: a test per page when saving, and a daily check that reports a key that can also read firewall rules or users |
| Proxmox VE | User and token with role *PVEAuditor* on `/` (`.Audit` rights only) | Yes: reports a token that can do more than read, and explains empty results caused by privilege separation |
| TP-Link Easy Smart | Admin login (no read-only user exists) | Logs out after each read; backs off after a refused login |
| Pi-hole 6 | App password | Logs out after each read |
| AdGuard Home | User name and password | No, AdGuard Home has no read-only login |
| Technitium DNS Server | API token of a user with only *View* on *DhcpServer* | Yes: reported when the token can also change things |
| openmediavault | Admin login (no read-only admin exists) | Logs out after each read |
| Synology | Member of *administrators*, denied every application and shared folder | Yes: explains when the account is not an administrator, and reports an account that can open files |
| TrueNAS 25.04 and newer | API key of a user with the role *Readonly Admin* | Yes: reports a key that can change something |
| TrueNAS CORE, SCALE up to 24.10 | API key (always full rights: no read-only key exists) | No: there is nothing to limit |
| Unraid | API key with the role *Viewer* | Yes: reports a key that can change something |
| QNAP | Account with the delegated role *System Monitoring* | Yes: explains when the role is missing, and reports an administrator account |
| Docker host | A read-only API proxy (containers and info only) | Yes: reports an API that allows writes |
| Portainer | Access token of a non-administrator user | Yes: reports an administrator token |
| Network printer (SNMP) | Read-only community (v2c) or a v3 user | No (as for switches) |
| Managed switch (SNMP) | Read-only community (v2c), or a v3 user with a read-only view (recommended: v2c sends the community unencrypted) | No: SNMP cannot tell whether a community may also write, so give it read access only |
| Wifi systems and routers through Home Assistant | Nothing extra: uses the entities of the integration you already have | – |
| Certificates | Nothing: reads the TLS certificate of devices with an `https://` web address, of the router and connections that use https, and Home Assistant's own certificate (its `ssl_certificate` file, else its external https URL) | – |

Passwords, tokens and API keys are stored in the HomeCMDB config entry (like any Home Assistant integration) and are part of HomeCMDB back-ups; keep downloaded back-ups safe.

## Suggestions

HomeCMDB suggests where a source would help: devices that look like a Proxmox host, an Easy Smart switch, OPNsense, pfSense, OpenWrt, Pi-hole, AdGuard Home, Technitium, openmediavault, a Synology, a QNAP, a TrueNAS or an Unraid server, devices a Home Assistant integration supports but that are not set up (Home Assistant's own discovery and DHCP matchers), and systems such as UniFi, FRITZ!Box or printers that Home Assistant does not know yet. Suggestions are not counted as problems and can be ignored.

## Adding an adapter

Adapters are small classes; nothing in HomeCMDB is specific to one brand outside them.

| Kind | Base class | Register in | Implement |
| --- | --- | --- | --- |
| Router (ARP/DHCP) | `RouterAdapter` (`adapters/base.py`) | `ADAPTERS` (`adapters/__init__.py`) | `options_schema`, `async_get_router_info`, `async_get_clients`; optionally `async_excess_privileges` |
| Device you log in on | `DeviceAdapter` (`adapters/devices.py`) | `CONNECTION_ADAPTERS` | return `DeviceData` with ports, nodes, guests or clients |
| Wifi / tracker integration in HA | `TrackerSource` or `WifiSource` (`wifi.py`) | `WIFI_SOURCES` | map the integration's entities to access point, band and network |

Add the texts for the settings to `translations/en.json` (complete, it is the fallback) and `translations/nl.json`, and a test with recorded API answers under `tests/`.

## Home batteries

HomeCMDB has no connection of its own for home batteries: it reads what their Home Assistant integration already shows. Nothing to set up, and no list of brands to keep up to date.

| How the integration shows the battery | Examples | What HomeCMDB does |
| --- | --- | --- |
| A device of its own | HomeWizard, Marstek, Sessy, Indevolt, Zendure, Anker SOLIX, sonnen | Gives it the role *Home battery* |
| Behind a gateway | Enphase, Tesla Powerwall | Links each battery to the gateway |
| As values of a hybrid inverter | GoodWe, SMA, Growatt, SolaX, Fox ESS, Kostal | Makes an item for the battery, linked to the inverter |

These are examples, not a promise: none has been checked with a real battery (see [Test status](testing.md)). What you see depends on the integration; many do not report capacity or battery health. If a battery is missed or something else is taken for one, please report the names, units and device classes of its entities. The class can always be changed by hand.
