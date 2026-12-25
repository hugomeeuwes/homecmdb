# API

Everything the panel does goes through the interfaces below, so you can use them in automations, scripts or your own dashboards.

## Entities

| Entity | State | Attributes |
| --- | --- | --- |
| `sensor.homecmdb_configuration_items` | Number of items in the inventory | – |
| `sensor.homecmdb_open_problems` | Number of open problems (not ignored, not under maintenance; suggestions and new devices do not count) | `problems` (most important first: `rule`, `severity`, `priority`, `since`, `ci_ids`, `names`, and per rule `title`, `installed_version`, `latest_version`, `ip`, `count`), `by_rule`, `by_severity`, `new_devices`. The attributes are not written to the recorder. |

## Events

| Event | When | Data |
| --- | --- | --- |
| `homecmdb_problem_opened` | A problem opens (also when it opens after a maintenance window). Can be switched off under *Modules*. | `key`, `rule`, `severity`, `ci_ids`, `names` |
| `homecmdb_weekly_report` | The weekly report was made | `period_start`, `new`, `gone`, `changes`, `problems_open`, `problems_opened`, `problems_closed`, `lifecycle`, `batteries`, `certificates`, `vulnerabilities` |

Example: a phone notification for new problems with high priority.

```yaml
triggers:
  - trigger: event
    event_type: homecmdb_problem_opened
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.severity == 'error' }}"
actions:
  - action: notify.mobile_app_phone
    data:
      title: "Home network"
      message: "{{ trigger.event.data.rule }}: {{ trigger.event.data.names | join(', ') }}"
```

## Problem rules

`offline`, `new_device` (notice, not counted), `ip_conflict`, `ip_reused`, `update_available`, `battery_low`, `supply_low`, `storage_problem`, `internet_down`, `warranty_expiring`, `end_of_life`, `certificate_expiring`, `vulnerability`, `router_privileges`, `connection_privileges`, `connection_failed`, `connect_suggestion` (advice, not counted). Severities: `info`, `warning`, `error`. Priority: 1–99 (high ≥ 65, medium ≥ 40). Status: `open`, `ignored`, `exception`, `maintenance`.

## Websocket commands

All commands need an administrator. Send them with `hass.callWS({type: "homecmdb/…", …})` from the frontend or any websocket client.

| Command | Purpose |
| --- | --- |
| `homecmdb/inventory` | All items, relations and merge suggestions |
| `homecmdb/subscribe` | Message on every inventory change |
| `homecmdb/scan` | Scan now (router, wifi, registries), then check problems |
| `homecmdb/rediscover` | One item again (`ci_id`): router and its connections, reachability, certificate |
| `homecmdb/merge`, `homecmdb/split`, `homecmdb/dismiss_suggestion` | Merge items, split a source off, mark a suggestion as "not the same" |
| `homecmdb/add_manual`, `homecmdb/remove_manual` | Devices added by hand |
| `homecmdb/remove_gone` | Delete an item (`ci_id`) that is gone from Home Assistant and the network (`removable` is true) |
| `homecmdb/set_overrides` | Own values for an item (name, class, area, purchase/warranty fields, remarks, …) |
| `homecmdb/add_relation`, `homecmdb/remove_relation` | Own relations |
| `homecmdb/changes` | Change history (optionally `ci_id`) |
| `homecmdb/problems` | Problems, exceptions, maintenance windows, batteries |
| `homecmdb/problems/history` | Problem history (optionally `ci_id`) |
| `homecmdb/problems/ignore` | `key`, `scope` (`once`, `exception`, `version`), `reason`; for exceptions `ci_id`, `until`, `days` (0 = Monday), `from`, `to` (HH:MM), `entity_id`, `state` |
| `homecmdb/problems/unignore`, `homecmdb/problems/delete_exception` | Undo |
| `homecmdb/problems/maintenance/add` | `name`, `start`, `end` (ISO date-time) and/or `days`, `from`, `to`; optional `ci_ids` |
| `homecmdb/problems/maintenance/delete` | `window_id` |
| `homecmdb/problems/investigate` | `key`, optional `agent` (an `ai_task.*` or `conversation.*` entity): checklist and the AI's answer |
| `homecmdb/ai/agents` | AI Task entities and conversation agents that can investigate |
| `homecmdb/export` | `format`: `xlsx` or `csv` |
| `homecmdb/cve/status`, `homecmdb/cve/set_cpe`, `homecmdb/cve/check` | Vulnerability module |
| `homecmdb/ipam` | IP addresses per subnet |
| `homecmdb/port_scan`, `homecmdb/port_scan/dismiss` | Try the usual ports of one item (`ci_id`) and say what they point to; turn that suggestion down |
| `homecmdb/certs`, `homecmdb/certs/check` | Certificate watch |
| `homecmdb/report`, `homecmdb/report/create` | Weekly report |
| `homecmdb/backups`, `homecmdb/backup/create`, `homecmdb/backup/delete`, `homecmdb/backup/restore` | Back-ups |

## HTTP endpoints

For administrators, with the usual Home Assistant authentication; downloads go through signed paths.

| Path | Purpose |
| --- | --- |
| `POST /api/homecmdb/manual/<ci_id>?name=…`, `POST /api/homecmdb/invoice/<ci_id>?name=…` | Upload a manual or invoice (PDF, image or text, at most 15 MB) |
| `GET /api/homecmdb/<manual or invoice>/<ci_id>/<name>` | Download it |
| `POST /api/homecmdb/backup`, `GET /api/homecmdb/backup/<name>` | Upload or download a back-up |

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

## Dashboard card

```yaml
type: custom:homecmdb-card
entity: sensor.homecmdb_open_problems   # optional, found by itself
title: Home network                     # optional
show: all                               # all | problems | updates
max_items: 8                            # optional
```

The card reads the sensor's attributes, so it also works for users who are not administrators. Tapping it opens the HomeCMDB panel.
