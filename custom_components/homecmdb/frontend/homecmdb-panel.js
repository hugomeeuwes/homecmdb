// HomeCMDB sidebar panel. Plain web component: no build step, no external
// dependencies, so it loads straight from the integration folder.

// The map code (and Cytoscape) only loads when the map is opened. The version
// in the panel URL is passed on, so an update is not hidden by the cache.
const VERSION = new URL(import.meta.url).search;
let mapModule = null;
const loadMap = async () =>
  (mapModule ||= await import(new URL(`./homecmdb-map.js${VERSION}`, import.meta.url).href));
let iconsModule = null;
const loadIcons = async () =>
  (iconsModule ||= await import(new URL(`./homecmdb-icons.js${VERSION}`, import.meta.url).href));

// Rules that are advice, not problems (not counted, shown apart).
const ADVICE_RULES = new Set(["connect_suggestion"]);
// News, not problems: shown apart, can be confirmed all at once.
const NOTICE_RULES = new Set(["new_device"]);
// A problem with more items than this lists the first ones and "and N more".
const NAMES_SHOWN = 5;
const notCounted = (p) => ADVICE_RULES.has(p.rule) || NOTICE_RULES.has(p.rule);
// Priority 1-99 from the backend (severity, kind of problem, impact).
const PRIORITY_HIGH = 65;
const PRIORITY_MEDIUM = 40;
const SEVERITY_ORDER = { error: 0, warning: 1, info: 2 };
const priorityLevel = (p) =>
  (p.priority || 0) >= PRIORITY_HIGH ? "high" : (p.priority || 0) >= PRIORITY_MEDIUM ? "medium" : "low";
// Most important first: priority, then severity, then newest.
const sortProblems = (list) =>
  [...list].sort(
    (a, b) =>
      (b.priority || 0) - (a.priority || 0) ||
      (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9) ||
      (a.since < b.since ? 1 : a.since > b.since ? -1 : 0),
  );
// What a kind of problem means for a service that needs the item. Every other
// kind (update, vulnerability, storage filling up, ...) leaves it working.
const DOWN_RULES = new Set(["offline"]);
const LIMITED_RULES = new Set(["ip_conflict", "internet_down"]);
// As an error these also hurt a service that uses the item itself: an expired
// certificate, a printer without toner.
const DIRECT_LIMITED_RULES = new Set(["certificate_expiring", "supply_low"]);
// Relations to what an item cannot do without, and (backwards) to its parts.
const NEED_RELS = new Set(["depends_on", "runs_on"]);
const PART_RELS = new Set(["part_of", "passthrough_to"]);
const isStopped = (ci) => Boolean(ci?.run_state) && ci.run_state !== "running";
const SERVICE_DOT = { ok: "online", attention: "attention", degraded: "degraded", down: "offline", unknown: "unknown" };
const LIFE_RULES = new Set(["warranty_expiring", "end_of_life"]);
// Life cycle fields in the edit form: [field, label, input type].
const LIFE_FIELDS = [
  ["purchase_date", "f_purchase_date", "date"],
  ["purchased_from", "f_purchased_from", "text"],
  ["purchase_price", "f_purchase_price", "number"],
  ["warranty_until", "f_warranty_until", "date"],
  ["end_of_life", "f_end_of_life", "date"],
  ["manual_url", "f_manual_url", "url"],
];

// Uploadable documents per CI: kind (URL /api/homecmdb/<kind>), label key.
const DOC_KINDS = [
  ["manual", "f_manual"],
  ["invoice", "f_invoice"],
];
const hasDoc = (ci) => DOC_KINDS.some(([kind]) => ci[`${kind}_file`]);

const TEXT = {
  en: {
    title: "HomeCMDB",
    refresh: "Refresh",
    more_actions: "More actions",
    filters: "Filters",
    filters_active: "Filters ({count})",
    scan_now: "Scan now",
    scanning: "Scanning…",
    scan_router_failed: "Scan done, but the router could not be reached.",
    conflict_same_device: "Probably one device ({hints}).",
    conflict_merge: "Merge into one item",
    hint_same_hostname: "same hostname",
    hint_merge_suggestion: "merge suggestion",
    hint_random_mac: "private (random) MAC address",
    search: "Search name, IP, MAC, model…",
    view: "Show",
    view_devices: "Devices",
    view_all: "Everything",
    view_software: "Software & services",
    class: "Class",
    all_classes: "All classes",
    source: "Source",
    all_sources: "All sources",
    source_both: "HA and router",
    source_ha: "Only in HA",
    source_router: "Only on the network",
    source_manual: "Added by hand",
    source_connection: "Read via login (Proxmox, switch)",
    source_connection_badge: "Login",
    manual: "Manual",
    export_xlsx: "Excel",
    export_csv: "CSV",
    export_title: "Download the inventory (Excel: items, relations, problems and exceptions; CSV: items only)",
    add_device: "+ Device",
    add_title: "Add a device by hand",
    add_help: "For devices Home Assistant and the router cannot see. With a MAC address, router and wifi data are added automatically.",
    add_name: "Name",
    add_ip: "IP address (optional)",
    add_mac: "MAC address (optional)",
    add_save: "Add",
    remove_manual: "Remove this device",
    remove_gone: "Delete this item",
    remove_gone_confirm: "Delete \"{name}\" from HomeCMDB? Your own values, uploaded documents and relations for this item are deleted too. This cannot be undone.",
    status: "Status",
    all_statuses: "Any status",
    online: "Online",
    offline: "Offline",
    unknown: "Unknown",
    show_removed: "Show removed",
    show_disabled: "Show disabled",
    count: "{shown} of {total} items",
    mode_list: "List",
    mode_map: "Map",
    mode_batteries: "Batteries",
    mode_lifecycle: "Warranty",
    mode_ipam: "IP addresses",
    mode_certs: "Certificates",
    svc_affects: "Affects: {services}",
    mode_services: "Services",
    cls_business_service: "Business service",
    svc_col_status: "Status",
    svc_col_members: "Depends on",
    svc_col_trouble: "Reason",
    svc_ok: "Working",
    svc_attention_update: "Working, 1 update available",
    svc_attention_updates: "Working, {count} updates available",
    svc_attention_one: "Working, 1 point of attention",
    svc_attention_more: "Working, {count} points of attention",
    svc_degraded: "Limited",
    svc_down: "Disrupted",
    svc_unknown: "No dependencies yet",
    svc_items: "{count} items",
    svc_empty: "No services yet. A service is something your household uses, such as Photos, Internet or Heating. Add one with \"+ Device\" and class \"Business service\", then open it and add \"depends on\" relations to the application or device it uses (for example the Immich container). Everything underneath (VM, host, disks, network) follows automatically.",
    section_service_members: "Needs (everything underneath)",
    section_used_by: "Needed for services",
    mode_report: "Report & back-up",
    report_off: "The weekly report is switched off (Settings → HomeCMDB → Configure → Back-up and weekly report).",
    report_none: "No weekly report yet. It is made every {day} at {hour}:00.",
    report_head: "Weekly report of {date} ({when}), the 7 days before.",
    report_make: "Make report now",
    report_making: "Making report…",
    report_new: "New devices",
    report_gone: "Gone",
    report_changes: "Changes",
    report_changes_text: "{n} changes on {c} items",
    report_changes_off: "Change history is off: new and gone devices are not known.",
    report_problems: "Problems",
    report_problems_text: "{open} open, {opened} new and {closed} solved this week",
    report_lifecycle: "Warranty / end of life",
    report_batteries: "Low batteries",
    report_certificates: "Certificates",
    report_vulnerabilities: "Vulnerabilities",
    report_nothing: "none",
    report_more: "and {n} more",
    backups_title: "Back-ups",
    backups_info: "Everything HomeCMDB keeps (your edits, merges, manual devices, ignores, history) plus its settings{docs}. Automatic: {auto}; the newest {keep} are kept. Settings include passwords of your connections: keep a downloaded back-up safe.",
    backups_docs: ", manuals and invoices",
    backups_auto_off: "off",
    backups_auto_days: "every {n} days",
    backups_none: "No back-ups yet.",
    backup_make: "Make back-up now",
    backup_open: "Back-up",
    backup_open_title: "Make a back-up, or import one",
    backup_upload: "Import back-up",
    backup_download: "Download",
    backup_restore: "Restore",
    backup_delete: "Delete",
    backup_busy: "Busy…",
    backup_confirm_restore: "Restore the back-up of {date}? Everything HomeCMDB keeps and its settings go back to that moment. A back-up of the current state is made first.",
    backup_confirm_delete: "Delete the back-up of {date}?",
    backup_restored: "Back-up restored.",
    backup_uploaded: "The back-up is in the list below, but not restored yet. Choose Restore to do so.",
    backup_failed_last: "Last automatic back-up failed: {error}",
    reason_auto: "automatic",
    reason_manual: "by hand",
    "reason_before-restore": "before restore",
    reason_upload: "uploaded",
    weekdays: "Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday",
    ipam_off: "The IP overview is switched off (Settings → HomeCMDB → Configure → Modules).",
    ipam_empty: "No IPv4 addresses known yet. Set up a router adapter (Settings → HomeCMDB → Configure → Router) to see all addresses on your network.",
    ipam_no_router: "Without a router adapter only addresses from Home Assistant are shown.",
    ipam_subnet: "{subnet} · {used} in use · {free} free · {online} online",
    ipam_conflicts: "{count} conflict(s)",
    ipam_free: "Free",
    ipam_more: "and more",
    col_ip: "IP address",
    col_mac: "MAC",
    col_assignment: "Assignment",
    kind_router: "Router",
    kind_reserved: "DHCP reservation",
    kind_dhcp: "DHCP lease",
    kind_fixed: "Fixed (no lease)",
    kind_known: "Only from Home Assistant",
    ipam_shared: "shared",
    ipam_shared_title: "More than one device has (recently) used this address",
    ipam_conflict_title: "IP conflict: open problem",
    certs_off: "The certificate watch is switched off (Settings → HomeCMDB → Configure → Modules).",
    certs_empty: "No devices with an https:// web address. The router and connections that use https are watched automatically; for other devices open the device and fill in its configuration URL (Edit).",
    certs_last: "Last checked {when}. Warning {days} days before expiry.",
    certs_never: "Not checked yet (runs 2 minutes after start, then daily).",
    certs_running: "Checking certificates…",
    certs_check: "Check now",
    col_address: "Address",
    col_expires: "Expires",
    col_issuer: "Issuer",
    cert_self_signed: "self-signed",
    cert_private_ca: "own CA (not publicly trusted)",
    update_packages: "Packages: {packages}",
    cert_left: "{days} days left",
    cert_expired: "expired",
    f_certificate: "Certificate",
    rule_certificate_expiring: "Certificate expires",
    desc_certificate_expiring: "Certificate of {host} valid until {date}",
    section_lifecycle: "Purchase, warranty and documents",
    f_purchase_date: "Purchase date",
    f_purchased_from: "Bought at",
    f_purchase_price: "Price",
    f_warranty_until: "Warranty until",
    f_end_of_life: "Expected end of life",
    f_support: "Support",
    support_ended: "no longer supported",
    support_security_only: "security fixes only",
    support_latest: "latest {version}",
    f_manual: "Manual",
    f_manual_url: "Manual (link)",
    f_invoice: "Invoice",
    f_documents: "Documents",
    f_notes: "Remarks",
    notes_add: "Add",
    life_hint: "Entered by hand; nothing overwrites these. A warning appears {days} days before the warranty ends (Settings → HomeCMDB → Configure → Problem rules).",
    life_none: "No purchase or warranty data yet.",
    life_empty: "No devices with purchase or warranty data in this selection. Open a device and choose Edit under “Purchase, warranty and documents”.",
    manual_upload: "Upload file",
    manual_remove: "Remove file",
    manual_open: "Open file",
    manual_link: "Open link",
    manual_types: "PDF, image or text, at most 15 MB. Stored in /config/homecmdb (manuals, invoices).",
    upload_manual: "Upload manual",
    upload_invoice: "Upload invoice",
    manual_uploading: "Uploading…",
    warranty_left: "{days} days left",
    warranty_ended: "ended",
    eol_reached: "reached",
    rule_warranty_expiring: "Warranty ends soon",
    rule_end_of_life: "End of life",
    desc_warranty_expiring: "Warranty until {date}",
    desc_end_of_life: "Expected end of life {date}",
    bat_level: "Battery",
    bat_type: "Type",
    bat_changed: "Changed",
    bat_none: "No devices with a battery in this selection.",
    bat_unknown: "unknown",
    bat_low_flag: "low",
    bat_ok_flag: "ok",
    bat_threshold: "Warning at {threshold}% or lower (Settings → HomeCMDB → Configure → Problem rules).",
    rule_battery_low: "Battery low",
    rule_supply_low: "Printer supply low",
    rule_storage_problem: "Storage problem",
    rule_internet_down: "Internet connection down",
    desc_internet_down: "{name}",
    section_wan: "Internet connection",
    f_wan_interface: "Interface",
    f_wan_status: "Link",
    f_wan_ipv4: "WAN IPv4",
    f_wan_ipv6: "WAN IPv6",
    f_wan_gateway: "Gateway",
    f_wan_gateway_status: "Gateway status",
    f_wan_delay: "Delay",
    f_wan_loss: "Packet loss",
    f_wan_ip: "WAN IP",
    desc_storage_problem: "{name}",
    section_storage: "Storage",
    f_filesystems: "File systems",
    f_fs_used: "Used",
    f_fs_device: "Partition",
    f_fs_type: "Type",
    f_fs_mount: "Mounted at",
    f_fs_raid: "RAID type",
    f_fs_health: "Status",
    f_disk_size: "Size",
    f_smart: "SMART health",
    f_system_disk: "System disk",
    f_wearout: "Life left (SSD)",
    f_disk_type: "Type",
    f_share_path: "Path",
    f_share_protocols: "Shared via",
    f_share_fs: "File system",
    f_share_access: "Access",
    share_guest: "guests allowed",
    share_read_only: "read only",
    f_nfs_clients: "NFS clients",
    desc_supply_low: "{name}",
    section_printer: "Printer",
    f_printer_status: "Status",
    f_page_count: "Page counter",
    f_supplies: "Supplies",
    supply_some_left: "some left",
    pstatus_idle: "Idle",
    pstatus_printing: "Printing",
    pstatus_warmup: "Warming up",
    desc_battery_low: "{level}{type}",
    map_relayout: "Rearrange",
    map_system: "System",
    map_all_systems: "All systems",
    layer_network: "Network",
    layer_devices: "Device links (Zigbee, hubs)",
    layer_hosting: "Runs on",
    layer_depends: "Depends on",
    map_focus: "Only the branch of the selected item",
    map_more: "Layers and legend",
    map_isolated: "Show unconnected items",
    map_fit: "Fit",
    map_loading: "Loading map…",
    map_empty: "Nothing to show. Change the filters or show unconnected items.",
    map_failed: "The map could not be loaded: {error}",
    map_help: "Click an item for a short summary, double-click for details, right-click (or long press) for more actions. Drag the background or use the scrollbars to move around, scroll to zoom. Faded items are shown for context (on the way to the router or host). Border: green online, dashed offline, orange/red problem.",
    legend_wifi: "wifi",
    legend_zigbee: "Zigbee/Z-Wave mesh",
    legend_zigbee_weak: "weak Zigbee link (LQI < 80)",
    f_mesh_parent: "Zigbee via",
    f_mesh_role: "Zigbee role",
    f_mesh_neighbors: "Zigbee neighbours",
    mesh_coordinator: "coordinator",
    mesh_router: "router",
    mesh_end_device: "end device",
    mesh_rel_parent: "parent",
    mesh_rel_child: "child",
    mesh_rel_sibling: "neighbour",
    mesh_rel_other: "other",
    legend_runs_on: "runs on",
    legend_depends_on: "depends on",
    col_name: "Name",
    col_class: "Class",
    col_model: "Manufacturer / model",
    col_area: "Area",
    col_ip: "IP address",
    col_status: "Status",
    col_last_seen: "Last seen",
    col_source: "Source",
    empty: "No items match these filters.",
    loading: "Loading inventory…",
    error: "Could not load the inventory: {error}",
    close: "Close",
    open_device: "Open device in HA",
    open_config: "Open device web page",
    section_general: "General",
    edit: "Edit",
    edit_hint: "Changed fields are kept as your own value; sources no longer overwrite them. Empty a field or use ↺ to go back to the automatic value.",
    reset_auto: "Back to automatic",
    f_configuration_url: "Configuration URL",
    section_network: "Network",
    section_ha: "Home Assistant",
    section_relations: "Relations",
    f_ci_id: "CI id",
    f_first_seen: "First seen",
    f_manufacturer: "Manufacturer",
    f_model: "Model",
    f_firmware: "Firmware",
    f_hardware_version: "Hardware version",
    f_icon: "Map icon",
    icon_upload: "Picture…",
    icon_uploaded: "own picture",
    icon_for_class: "Use this icon for every {cls}",
    icon_class_set: "Icon chosen for every {cls}.",
    icon_class_reset: "Back to the automatic icons",
    icon_hint: "An icon name such as mdi:router-wireless (see pictogrammers.com/library/mdi), a file under /local/, or a picture of your own (made 64×64). Empty = automatic.",
    icon_invalid: "Use mdi:<name>, a /local/ file or a picture.",
    icon_bad_file: "This file is not a picture.",
    f_serial_number: "Serial number",
    f_area: "Area",
    f_floor: "Floor",
    f_labels: "Labels",
    f_ip: "IP addresses",
    f_hostname: "Hostname",
    f_connection: "Connection",
    f_access_point: "Access point",
    f_wifi_network: "Wifi network",
    conn_wired: "wired",
    conn_wireless: "wireless",
    net_main: "main network",
    net_guest: "guest network",
    net_iot: "IoT network",
    f_interfaces: "Interfaces",
    f_integrations: "Integrations",
    f_capabilities: "Capabilities",
    f_present: "In Home Assistant",
    f_disabled: "Disabled",
    yes: "yes",
    no: "no",
    removed: "removed",
    manual: "manual",
    rel_out: "{type} →",
    rel_in: "← {type}",
    no_relations: "No relations yet.",
    cls_hardware: "Hardware",
    cls_network_device: "Network device",
    cls_iot_device: "Smart-home device",
    cls_media_device: "Media device",
    cls_energy_device: "Energy device",
    cls_vehicle: "Vehicle",
    rel_reads: "reads",
    legend_reads: "reads (meter)",
    tr_p1: "P1 port",
    tr_mbus: "M-Bus (via the electricity meter)",
    section_energy: "Energy",
    f_energy_role: "Role",
    f_protocol: "Protocol",
    f_equipment_id: "Equipment id",
    f_meter_model: "Meter reports",
    f_meter_code: "Meter code",
    f_phases: "Phases",
    f_p1_connection: "P1 cable",
    f_derived_from: "Known via",
    role_electricity_meter: "Electricity meter (smart meter)",
    role_gas_meter: "Gas meter",
    role_water_meter: "Water meter",
    role_heat_meter: "Heat meter",
    role_p1_reader: "P1 reader",
    role_energy_monitor: "Energy monitor (sub-meter, socket)",
    role_solar_inverter: "Solar inverter",
    role_micro_inverter: "Micro inverter",
    role_solar_gateway: "Solar gateway (Envoy, DTU, ECU)",
    role_battery: "Home battery",
    role_battery_gateway: "Battery gateway or hub",
    f_battery_soc: "State of charge",
    f_battery_capacity: "Capacity",
    f_battery_health: "Battery health",
    f_battery_cycles: "Charge cycles",
    role_ev_charger: "EV charger",
    role_meter_reader: "Smart meter reader",
    role_ups: "UPS",
    f_ups_status: "Status",
    f_ups_runtime: "Runtime on battery",
    f_ups_load: "Load",
    f_ups_rating: "Rated power",
    f_ups_battery_date: "Battery date",
    cls_client: "Phone / computer",
    cls_hypervisor: "Hypervisor",
    cls_virtual_machine: "Virtual machine",
    cls_container: "Container",
    cls_file_system: "File system",
    cls_operating_system: "Operating system",
    cls_application: "Application",
    cls_service: "Service",
    cls_unknown: "Unclassified",
    rel_connected_to: "connected to",
    rel_runs_on: "runs on",
    rel_part_of: "part of",
    rel_passthrough_to: "passed through to",
    rel_depends_on: "depends on",
    rel_only_advised: "Show only recommended relations",
    rel_advised: "Recommended",
    rel_others: "Other",
    rel_help_runs_on: "This item runs on the chosen item, such as an application on a virtual machine.",
    rel_help_part_of: "This item is a part of the chosen item, such as a disk in a computer.",
    rel_help_passthrough_to: "This piece of hardware is given directly to one virtual machine or container, which then uses it alone. For example a network card passed through to the router VM.",
    rel_help_connected_to: "This item is connected to the chosen item, by cable or wireless, such as a computer to a switch.",
    rel_help_depends_on: "This item does not work without the chosen item, such as a service without its application.",
    rel_help_reads: "This item reads data from the chosen item, such as a computer from a smart meter.",
    add_relation: "Add relation",
    remove_relation: "Remove relation",
    section_members: "Merged from",
    split: "Split off",
    merge_with: "Merge with another item",
    merge: "Merge",
    dismiss: "Not the same",
    name_suggestions: "Better names ({count})",
    name_suggestions_hint: "These names say little. HomeCMDB is not sure about the better name, so you choose.",
    name_use: "Use this name",
    name_keep: "Keep current name",
    name_better: "Better name?",
    name_original: "Original name",
    name_restore: "Use original name",
    suggestions: "{count} possible duplicates",
    suggestions_hint: "These items look like the same device. Merge them, or mark them as different.",
    action_failed: "Action failed: {error}",
    match_manual: "merged by you",
    match_mac: "same MAC address",
    match_upnp: "same UPnP device",
    match_bluetooth: "same Bluetooth address",
    match_zigbee: "same Zigbee address",
    match_serial_number: "same serial number",
    match_identifier: "same device id",
    match_same_name: "same name",
    match_near_mac: "nearly the same MAC address",
    match_host_address: "the integration uses this device's IP address",
    match_vm_address: "same IP address as this virtual machine",
    match_zigbee_mac: "Zigbee address made from this MAC address",
    match_vendor_id: "same device id (with a prefix)",
    match_same_container: "same name on the same server",
    match_same_disk: "same disk on the same server",
    match_same_vm: "both are the system in the same virtual machine",
    match_same_model: "same manufacturer and model",
    match_online_together: "went online or offline at the same moment {count} times, on {days} days",
    match_host_model: "network name is the model",
    match_virtual_machine: "the virtual machine it runs in",
    match_similar_name: "similar name, same manufacturer",
    problems: "{count} problems",
    problems_none: "No open problems",
    history: "History",
    history_hide: "Hide history",
    history_empty: "No problems in the history yet.",
    history_off: "Problem history is off (settings, Problem rules and history).",
    history_open: "still open",
    history_line: "{opened} – {closed}",
    changes: "Changes",
    changes_recent: "Recent changes",
    changes_hide: "Hide changes",
    changes_empty: "No changes recorded yet. New values count once they have held for 10 minutes.",
    changes_off: "Change history is off (settings, Modules and disk use).",
    change_added: "Added to the inventory",
    change_removed: "No longer in the inventory (merged or cleaned up)",
    change_manual: "by hand",
    f_mac: "MAC addresses",
    f_relations: "Relations",
    f_name: "Name",
    f_ci_class: "Class",
    problems_ignored: "{count} ignored",
    show_ignored: "Show ignored",
    hide_ignored: "Hide ignored",
    rule_offline: "Offline",
    rule_new_device: "New device on the network",
    rule_ip_conflict: "IP address conflict",
    rule_ip_reused: "IP address handed out again, please check",
    desc_offline_router: "Last seen by the router {since}.",
    desc_offline_home_assistant: "All entities unavailable (started {since}).",
    offline_sleepy: "Sleepy device (battery or Zigbee end device): longer grace period.",
    desc_new_device: "First seen {since}. Not known in Home Assistant.",
    desc_new_device_random: "{count} addresses of type {kind} that picked a private (random) MAC, {online} of them online now. Phones, tablets and watches change such an address now and then, so these are usually devices you already know. Bundled into one notice; a new one opens it again.{cleanup}",
    random_cleanup: " Addresses that go away are cleaned up after {days} day(s).",
    and_more: "and {count} more",
    random_mac: "Random address",
    random_mac_title: "Private (random) MAC address: the device may change it. Cleaned up sooner once it is gone.",
    upstream: "Provider network",
    upstream_title: "Seen only on an internet (WAN) connection of the router, e.g. a provider's TV gateway: not part of the home network, so never reported as a new device.",
    last_seen_unknown: "Unknown",
    last_seen_via_network: "on the network",
    last_seen_via_home_assistant: "via Home Assistant",
    port_scan: "Port scan",
    port_scan_busy: "Scanning ports…",
    port_scan_title: "Tries about 45 usual ports of this device to find out what it may be. Nothing is sent and nobody logs in; a firewall or virus scanner may report it. Takes up to about 20 seconds.",
    section_port_scan: "Port scan",
    ps_open: "Open ports",
    ps_none: "None of the tried ports is open. That is normal for phones, tablets and many small devices, so it says little.",
    ps_silent: "No answer at all. The device may be asleep or away, or its firewall ignores everything.",
    ps_silent_online: "The device is online but ignores every port that was tried. Many phones and smart devices do that, so scanning again is not likely to tell more.",
    ps_silent_offline: "No answer. The device was offline at that moment; try again when it is online.",
    ps_absent: "Nothing uses this address now, so the device is off or away. Try again when it is online.",
    ps_at: "Scanned",
    ps_guess: "Assumption",
    ps_no_guess: "These ports do not point to one kind of device.",
    ps_likely: "Probably {kind}",
    ps_possible: "Possibly {kind}",
    ps_because: "because of open port(s) {ports}",
    ps_use: "Use class {class}",
    ps_dismiss: "Not right",
    ps_suggestions: "Recognised by port scan ({count})",
    ps_suggestions_hint: "An assumption from the open ports, not a fact. Nothing changes until you choose.",
    ps_kind_apple_mobile: "an iPhone or iPad",
    ps_kind_proxmox: "a Proxmox VE server",
    ps_kind_mikrotik: "a MikroTik router or switch",
    ps_kind_android_tv: "a TV or media player with Android TV / Google TV",
    ps_kind_samsung_tv: "a Samsung TV",
    ps_kind_lg_tv: "an LG TV",
    ps_kind_cast: "a Chromecast or other Google Cast device",
    ps_kind_sonos: "a Sonos speaker",
    ps_kind_heos: "a Denon or Marantz device with HEOS",
    ps_kind_printer: "a printer",
    ps_kind_camera: "a camera or video recorder",
    ps_kind_esphome: "an ESPHome device",
    ps_kind_tuya: "a Tuya device",
    ps_kind_home_assistant: "a machine running Home Assistant",
    ps_kind_windows: "a Windows computer",
    ps_kind_nas: "a NAS",
    ps_kind_plex: "a media server with Plex",
    ps_kind_roku: "a Roku player or TV",
    ps_kind_mac: "a Mac",
    ps_kind_airplay: "an AirPlay device (Apple TV, HomePod, TV, Mac)",
    ps_kind_router_dns: "a router or DNS server",
    ps_kind_mqtt: "a machine with an MQTT broker",
    ps_kind_file_server: "a computer or NAS that shares files",
    ps_kind_linux: "a Linux computer or server",
    rediscover: "Rediscover",
    rediscovering: "Rediscovering…",
    rediscover_title: "Ask the router and the connections of this item again, check whether it answers on its addresses and check its certificate. Home Assistant integrations are not asked to poll (cloud services count requests).",
    rediscover_reachable: "Answers on {address}.",
    rediscover_no_answer: "No answer on {addresses} (it may be asleep, or block every port).",
    rediscover_no_address: "No IP address known, so only the sources were read again.",
    rediscover_connections: "{count} connection(s) read again.",
    rediscover_certificate: "Certificate checked again.",
    cert_cloud: "Managed by the manufacturer (cloud): not checked",
    desc_ip_conflict: "{ip} is used by more than one device.",
    desc_ip_reused: "{ip} belongs to different devices according to different sources (their MAC addresses differ). HomeCMDB keeps them apart. Check the DHCP lease or reservation in your router.",
    reuse_leased: "owner according to the DHCP lease",
    reuse_now: "uses the address now",
    reuse_before: "used the address before",
    reuse_reserved: "reserved for this device",
    f_former_ip: "IP addresses used before",
    last_seen_at: "last seen {when}",
    last_seen_never: "never seen online",
    desc_router_privileges: "The API key can also read: {privileges}. HomeCMDB only reads; use a separate read-only user (Settings → HomeCMDB → Configure → Router shows how).",
    rule_vulnerability: "Known vulnerabilities",
    rule_connect_suggestion: "Logging in gives more information",
    rule_connection_privileges: "Login has more rights than needed",
    rule_connection_failed: "Connection could not be read",
    desc_connection_failed: "{name} {host}: {error}",
    desc_connection_privileges: "The login can also: {privileges}. HomeCMDB only reads; give it a read-only role (Settings → HomeCMDB → Configure → Connections shows how).",
    connect_proxmox: "Proxmox VE: with a read-only API token HomeCMDB sees the network cards of each VM and container, and which hardware (e.g. network cards) is passed through to them.",
    connect_tplink_easy_smart: "TP-Link Easy Smart switch: logging in shows model, firmware and which ports have a cable (and at what speed).",
    connect_opnsense: "OPNsense: as router adapter HomeCMDB reads the ARP table and DHCP leases (IP addresses, online status, unknown devices).",
    connect_pfsense: "pfSense: as router adapter HomeCMDB reads the ARP table and DHCP leases (IP addresses, online status, unknown devices). Needs the REST API package.",
    connect_openwrt: "OpenWrt: as router adapter HomeCMDB reads hosts, the ARP table, DHCP leases and wifi clients (IP addresses, online status, unknown devices).",
    connect_unraid: "Unraid: with a connection (read-only API key) HomeCMDB shows the array, pools and drives with their health, shares, virtual machines and containers.",
    connect_qnap: "QNAP: with a connection HomeCMDB shows its drives and volumes with their health and how full they are, shared folders and firmware updates.",
    connect_portainer: "Portainer: with a connection HomeCMDB reads every Docker environment in it: containers with image, version, state and ports, and Compose stacks, each running on its Docker host.",
    section_container: "Container",
    f_image: "Image",
    f_tag: "Tag",
    f_state: "State",
    f_run_state_vm: "VM status",
    f_run_state_container: "Container status",
    run_running: "Running",
    run_stopped: "Stopped",
    run_paused: "Paused",
    run_suspended: "Suspended",
    run_exited: "Stopped",
    run_restarting: "Restarting",
    run_created: "Created, not started",
    run_dead: "Failed",
    run_removing: "Being removed",
    f_project: "Compose project",
    f_published_ports: "Published ports",
    f_network_mode: "Network mode",
    f_os: "Operating system",
    connect_pi_hole: "Pi-hole: with a connection HomeCMDB reads its network table: every device that asks it for DNS, with MAC, IPv4 and IPv6 addresses and host names. If nothing asks it any more, it can be cleaned up.",
    connect_adguard: "AdGuard Home: with a connection HomeCMDB reads host names and, when it is your DHCP server, every device with MAC and address.",
    connect_technitium: "Technitium: when it is your DHCP server, a connection gives every device with MAC, address and host name.",
    connect_truenas: "TrueNAS: with a connection (read-only API key) HomeCMDB shows its drives and pools with their health, shares, virtual machines, apps and updates.",
    connect_synology: "Synology: with a connection HomeCMDB shows its drives (with health and SSD life left), how full each volume is, shared folders, virtual machines, containers and DSM and package updates.",
    connect_openmediavault: "openmediavault: with a connection HomeCMDB shows its disks (with SMART health), how full each file system is and pending package updates.",
    connect_unifi: "UniFi: the Home Assistant integration shows clients per access point and switch port.",
    connect_fritzbox: "FRITZ!Box: the Home Assistant integration shows connected devices and the internet connection.",
    connect_printer: "Printer: the Internet Printing Protocol (IPP) integration shows ink/toner levels and status.",
    connect_alarm_panel: "Alarm panel: check whether a Home Assistant integration or local API exists for it, keep its firmware up to date and do not expose it to the internet.",
    connect_ha_discovered: "Home Assistant found this device and can add it with the {name} integration (Settings > Devices & services, Discovered).",
    connect_ha_supported: "This device looks supported by the Home Assistant integration {name}, which is not set up yet.",
    connect_setup: "Set up",
    connect_ignore_hint: "Not useful? Ignore it.",
    advice_title: "Suggestions ({count})",
    f_connection_source: "Read via login",
    f_switch_port: "Switch port",
    f_ports: "Ports",
    port_down: "no cable",
    port_disabled: "off",
    desc_vulnerability: "{count} known vulnerabilities for {cpe}.",
    transport: "Connection",
    all_transports: "All connections",
    tr_wifi: "Wifi",
    tr_ethernet: "Ethernet",
    tr_thread: "Thread",
    tr_zigbee: "Zigbee",
    tr_zwave: "Z-Wave",
    tr_bluetooth: "Bluetooth",
    tr_other: "Other",
    map_group: "Group",
    map_group_title: "Draw boxes around items per connection type, subnet (IP range), router interface (with VLANs: one per VLAN), room, class or service.",
    map_group_none: "None",
    map_group_transport: "Connection type",
    map_group_subnet: "Subnet",
    map_group_segment: "Router interface / VLAN",
    map_group_area: "Room",
    map_group_ciClass: "Class",
    map_group_service: "Service",
    map_group_shared: "Several services",
    map_arrange: "Arrange",
    map_arrange_title: "Clusters: every hub in the middle of its own items. Tree: from the router to the right. Free: loosely spread, like a web.",
    map_arrange_clusters: "Clusters",
    map_arrange_tree: "Tree from the router",
    map_arrange_free: "Free",
    map_group_other_transport: "Other",
    map_group_other_subnet: "No IP address",
    map_group_other_segment: "Not seen by the router",
    map_group_other_area: "No room",
    map_group_other_ciClass: "Other",
    map_group_other_service: "Not part of a service",
    map_drag_branch: "Drag with branch",
    map_drag_branch_title: "Dragging an item also moves everything connected below it. Dragged items keep their place until you choose Rearrange.",
    map_zoom_in: "Zoom in",
    map_zoom_out: "Zoom out",
    map_menu_details: "Details",
    map_menu_center: "Center here",
    map_menu_relations: "Show relations",
    map_menu_focus: "Only this branch",
    map_menu_hide: "Hide",
    map_menu_hide_branch: "Hide with everything below",
    map_menu_fold: "Fold everything below",
    map_menu_unfold: "Unfold",
    map_menu_unpin: "Forget dragged position",
    map_menu_in_list: "Show in list",
    map_menu_clear: "Show everything again",
    map_menu_show_hidden: "Show hidden items ({n})",
    map_menu_more: "More actions",
    f_transport: "Connects via",
    show_stale: "Show old items",
    stale: "old",
    stale_title: "Gone longer than the clean-up setting; hidden unless 'Show old items' is on.",
    transient: "seen briefly",
    delete: "Delete",
    investigate: "Investigate",
    runbook: "Things to check",
    ai_ask: "Ask AI",
    ai_busy: "AI is thinking…",
    ai_privacy: "The AI gets the problem, this device (name, model, IP, firmware), what it hangs off, recent changes and earlier problems; it can only answer, not change anything.",
    ai_copy: "Copy for Claude (or another AI)",
    ai_copied: "Copied ✓",
    ai_copy_hint: "Puts the problem with its context on the clipboard; paste it in the Claude app or any other AI chat.",
    ai_answered_by: "The chosen AI failed; answered by {agent} (same integration).",
    ai_any: "Every AI integration of Home Assistant works here, e.g. Anthropic (Claude, needs an Anthropic API key), OpenAI, Google or a local Ollama.",
    ai_none: "No AI set up in Home Assistant. Add an AI Task or conversation agent (e.g. OpenAI, Google, Anthropic or a local Ollama) to ask an AI here.",
    maintenance: "Maintenance",
    maintenance_active: "active now",
    maintenance_hint: "Problems that start during maintenance are held back; if they are still there afterwards, they open. Give a period, a weekly schedule, or both.",
    maintenance_name: "What (e.g. router update)",
    maintenance_start: "From",
    maintenance_end: "Until",
    maintenance_weekly: "Or every week (optional):",
    maintenance_hour: "{n} h maintenance now",
    maintenance_plan: "Plan…",
    exc_conditions: "Only at certain times or while… (optional)",
    exc_conditions_hint: "Without these the exception always holds. With days/times it holds only then (22:00–06:00 runs past midnight); with an entity only while it has that state.",
    exc_entity: "Entity",
    exc_state: "has state",
    exc_when: "while {entity} is {state}",
    time_from: "from",
    time_to: "to",
    from_date: "from {date}",
    day_0: "Mon", day_1: "Tue", day_2: "Wed", day_3: "Thu", day_4: "Fri", day_5: "Sat", day_6: "Sun",
    new_devices: "New devices ({count})",
    confirm_all_new: "Confirm all",
    confirmed: "Confirmed",
    prio_high: "High",
    prio_medium: "Medium",
    prio_low: "Low",
    priority_title: "Priority {priority} of 99: from the severity, the kind of problem and how many devices depend on this one. Most important on top.",
    transient_title: "Seen for less than a day (a visitor, or a private MAC that changed); hidden sooner, see the clean-up setting.",
    rotating_mac: "changing MAC",
    previous_macs_note: "Uses a private MAC that changes; {count} earlier MAC address(es) were folded into this item.",
    f_previous_macs: "Earlier MAC addresses",
    class_reason: "guessed from {reason}",
    reason_hostname: "host name",
    reason_name: "device name",
    reason_vendor: "MAC manufacturer",
    reason_model: "model",
    reason_random_mac: "private (random) MAC address",
    reason_runs_apps: "programs running on it",
    section_cve: "Vulnerabilities (CVE)",
    cve_product: "Product (CPE)",
    cve_none: "No product found yet.",
    cve_state_no_model: "Home Assistant knows no model for this device, so there is nothing to search with. Enter the product (CPE) by hand.",
    cve_state_not_applicable: "Not checked: this device has no firmware version in Home Assistant and is not on the network (for example a tracker tag or a battery sensor). Enter a product (CPE) by hand to check it anyway.",
    cve_state_excluded: "Marked as not applicable: this device is not checked for vulnerabilities.",
    cve_not_applicable: "Not applicable (do not check this device)",
    cve_state_pending: "Not searched yet. The search runs a few minutes after start and daily, or now with “Check now”.",
    cve_nvd_notice: "This product uses the NVD API but is not endorsed or certified by the NVD.",
    cve_state_not_found: "The NVD product list has no product that fits this manufacturer and model.",
    cve_searched: "Searched for: {terms}",
    cve_no_version: "Firmware version unknown: only vulnerabilities that apply to all versions are reported.",
    cve_found_all: "{count} known vulnerabilities that apply to all versions",
    cve_clean_all: "No known vulnerabilities that apply to all versions.",
    cve_err_nvd_api_key: "The NVD does not accept the API key (it says “Invalid apiKey”), so HomeCMDB checks without it, which is slower. Request a new key and open the activation link in the NVD e-mail, then enter the new key.",
    cve_err_nvd_rate_limit: "The NVD is busy or limits the number of requests. Try again later.",
    cve_auto: "found automatically",
    cve_manual: "set by hand",
    cve_pick: "Several products match. Pick one:",
    cve_search_title: "Search for the product yourself",
    cve_search_help: "Words: every word must be in the product name of the NVD (e.g. “deco m5” or “hue bridge”); fewer words find more. Or a CPE pattern with * for any value: cpe:2.3:h:tp-link:deco_* (h = hardware, o = firmware/OS, a = software). Only your search is sent to the NVD. Pick a result to use it for this device.",
    cve_search_placeholder: "Words or cpe:2.3:o:vendor:product",
    cve_search: "Search",
    cve_search_busy: "Searching…",
    cve_search_found: "{shown} of {total} results; best fitting first:",
    cve_search_none: "Nothing found. Try fewer or other words, or a CPE pattern with *.",
    cve_current: "in use",
    cve_set: "Save",
    cve_clear: "Automatic",
    cve_placeholder: "cpe:2.3:o:vendor:product",
    cve_found: "{count} known vulnerabilities for version {version}",
    cve_clean: "No known vulnerabilities for version {version}.",
    cve_check: "Check now",
    cve_running: "Checking…",
    cve_last: "Last check {when}",
    cve_kev: "actively exploited",
    cve_epss: "{pct}% chance of exploitation",
    desc_update_available: "{title}: {installed} → {latest}",
    release_notes: "Release notes",
    ignore_version: "Until the next version",
    sev_info: "info",
    sev_warning: "warning",
    sev_error: "error",
    ignore: "Ignore…",
    ignore_once: "This time (until it is solved)",
    ignore_exception: "Always for this device and problem type",
    ignore_reason: "Reason (optional)",
    ignore_until: "Until (optional)",
    ignore_device: "Device",
    save: "Save",
    cancel: "Cancel",
    unignore: "Show again",
    delete_exception: "Remove exception",
    status_ignored: "ignored",
    status_exception: "exception",
    status_maintenance: "maintenance",
    section_problems: "Problems",
    section_exceptions: "Exceptions",
    no_problems: "No problems.",
    until: "until {date}",
    with_problems: "With problems",
  },
  nl: {
    title: "HomeCMDB",
    refresh: "Vernieuwen",
    more_actions: "Meer acties",
    filters: "Filters",
    filters_active: "Filters ({count})",
    scan_now: "Nu scannen",
    scanning: "Bezig met scannen…",
    scan_router_failed: "Scan klaar, maar de router was niet bereikbaar.",
    conflict_same_device: "Waarschijnlijk één apparaat ({hints}).",
    conflict_merge: "Samenvoegen tot één item",
    hint_same_hostname: "zelfde hostnaam",
    hint_merge_suggestion: "samenvoegvoorstel",
    hint_random_mac: "privé (willekeurig) MAC-adres",
    search: "Zoek op naam, IP, MAC, model…",
    view: "Toon",
    view_devices: "Apparaten",
    view_all: "Alles",
    view_software: "Software en services",
    class: "Klasse",
    all_classes: "Alle klassen",
    source: "Bron",
    all_sources: "Alle bronnen",
    source_both: "HA en router",
    source_ha: "Alleen in HA",
    source_router: "Alleen op het netwerk",
    source_manual: "Handmatig toegevoegd",
    source_connection: "Gelezen via login (Proxmox, switch)",
    source_connection_badge: "Login",
    manual: "Handmatig",
    export_xlsx: "Excel",
    export_csv: "CSV",
    export_title: "Inventaris downloaden (Excel: items, relaties, problemen en uitzonderingen; CSV: alleen items)",
    add_device: "+ Apparaat",
    add_title: "Apparaat handmatig toevoegen",
    add_help: "Voor apparaten die Home Assistant en de router niet zien. Met een MAC-adres worden router- en wifigegevens vanzelf aangevuld.",
    add_name: "Naam",
    add_ip: "IP-adres (optioneel)",
    add_mac: "MAC-adres (optioneel)",
    add_save: "Toevoegen",
    remove_manual: "Dit apparaat verwijderen",
    remove_gone: "Dit item verwijderen",
    remove_gone_confirm: "\"{name}\" uit HomeCMDB verwijderen? Je eigen waarden, geüploade documenten en relaties van dit item verdwijnen ook. Dit kan niet ongedaan worden gemaakt.",
    status: "Status",
    all_statuses: "Elke status",
    online: "Online",
    offline: "Offline",
    unknown: "Onbekend",
    show_removed: "Verwijderde tonen",
    show_disabled: "Uitgeschakelde tonen",
    count: "{shown} van {total} items",
    mode_list: "Lijst",
    mode_map: "Kaart",
    mode_batteries: "Batterijen",
    mode_lifecycle: "Garantie",
    mode_ipam: "IP-adressen",
    mode_certs: "Certificaten",
    svc_affects: "Raakt: {services}",
    mode_services: "Diensten",
    cls_business_service: "Dienst",
    svc_col_status: "Status",
    svc_col_members: "Hangt af van",
    svc_col_trouble: "Reden",
    svc_ok: "Werkt",
    svc_attention_update: "Werkt, 1 update beschikbaar",
    svc_attention_updates: "Werkt, {count} updates beschikbaar",
    svc_attention_one: "Werkt, 1 aandachtspunt",
    svc_attention_more: "Werkt, {count} aandachtspunten",
    svc_degraded: "Beperkt",
    svc_down: "Verstoord",
    svc_unknown: "Nog geen afhankelijkheden",
    svc_items: "{count} items",
    svc_empty: "Nog geen diensten. Een dienst is iets wat je huishouden gebruikt, zoals Foto's, Internet of Verwarming. Voeg er een toe met \"+ Apparaat\" en klasse \"Dienst\", open hem en voeg relaties \"hangt af van\" toe naar de applicatie of het apparaat dat hij gebruikt (bijvoorbeeld de Immich-container). Alles daaronder (VM, host, schijven, netwerk) volgt vanzelf.",
    section_service_members: "Heeft nodig (alles daaronder)",
    section_used_by: "Nodig voor diensten",
    mode_report: "Rapport & back-up",
    report_off: "Het weekrapport staat uit (Instellingen → HomeCMDB → Configureren → Back-up en weekrapport).",
    report_none: "Nog geen weekrapport. Het wordt elke {day} om {hour}:00 gemaakt.",
    report_head: "Weekrapport van {date} ({when}), over de 7 dagen daarvoor.",
    report_make: "Rapport nu maken",
    report_making: "Rapport wordt gemaakt…",
    report_new: "Nieuwe apparaten",
    report_gone: "Verdwenen",
    report_changes: "Wijzigingen",
    report_changes_text: "{n} wijzigingen op {c} items",
    report_changes_off: "Wijzigingshistorie staat uit: nieuwe en verdwenen apparaten zijn niet bekend.",
    report_problems: "Problemen",
    report_problems_text: "{open} open, {opened} nieuw en {closed} opgelost deze week",
    report_lifecycle: "Garantie / einde levensduur",
    report_batteries: "Bijna lege batterijen",
    report_certificates: "Certificaten",
    report_vulnerabilities: "Kwetsbaarheden",
    report_nothing: "geen",
    report_more: "en nog {n}",
    backups_title: "Back-ups",
    backups_info: "Alles wat HomeCMDB bewaart (je aanpassingen, samenvoegingen, handmatige apparaten, negeringen, historie) plus de instellingen{docs}. Automatisch: {auto}; de nieuwste {keep} blijven bewaard. De instellingen bevatten wachtwoorden van je koppelingen: bewaar een gedownloade back-up veilig.",
    backups_docs: ", handleidingen en facturen",
    backups_auto_off: "uit",
    backups_auto_days: "elke {n} dagen",
    backups_none: "Nog geen back-ups.",
    backup_make: "Back-up nu maken",
    backup_open: "Back-up",
    backup_open_title: "Een back-up maken of importeren",
    backup_upload: "Back-up importeren",
    backup_download: "Downloaden",
    backup_restore: "Herstellen",
    backup_delete: "Verwijderen",
    backup_busy: "Bezig…",
    backup_confirm_restore: "Back-up van {date} terugzetten? Alles wat HomeCMDB bewaart en de instellingen gaan terug naar dat moment. Eerst wordt een back-up van de huidige stand gemaakt.",
    backup_confirm_delete: "Back-up van {date} verwijderen?",
    backup_restored: "Back-up teruggezet.",
    backup_uploaded: "De back-up staat in de lijst hieronder, maar is nog niet teruggezet. Kies Herstellen om dat te doen.",
    backup_failed_last: "Laatste automatische back-up mislukt: {error}",
    reason_auto: "automatisch",
    reason_manual: "handmatig",
    "reason_before-restore": "voor herstel",
    reason_upload: "geüpload",
    weekdays: "maandag,dinsdag,woensdag,donderdag,vrijdag,zaterdag,zondag",
    ipam_off: "Het IP-overzicht staat uit (Instellingen → HomeCMDB → Configureren → Modules).",
    ipam_empty: "Nog geen IPv4-adressen bekend. Stel een routerkoppeling in (Instellingen → HomeCMDB → Configureren → Router) om alle adressen in je netwerk te zien.",
    ipam_no_router: "Zonder routerkoppeling staan alleen adressen uit Home Assistant hier.",
    ipam_subnet: "{subnet} · {used} in gebruik · {free} vrij · {online} online",
    ipam_conflicts: "{count} conflict(en)",
    ipam_free: "Vrij",
    ipam_more: "en meer",
    col_ip: "IP-adres",
    col_mac: "MAC",
    col_assignment: "Toewijzing",
    kind_router: "Router",
    kind_reserved: "DHCP-reservering",
    kind_dhcp: "DHCP-lease",
    kind_fixed: "Vast (geen lease)",
    kind_known: "Alleen uit Home Assistant",
    ipam_shared: "gedeeld",
    ipam_shared_title: "Meer dan één apparaat gebruikt(e) dit adres",
    ipam_conflict_title: "IP-conflict: open probleem",
    certs_off: "Certificaatbewaking staat uit (Instellingen → HomeCMDB → Configureren → Modules).",
    certs_empty: "Geen apparaten met een https://-webadres. Router en koppelingen via https worden vanzelf bewaakt; vul voor andere apparaten de configuratie-URL in (Bewerken).",
    certs_last: "Laatst gecontroleerd {when}. Waarschuwing {days} dagen voor het verloopt.",
    certs_never: "Nog niet gecontroleerd (gebeurt 2 minuten na het starten, daarna dagelijks).",
    certs_running: "Certificaten worden gecontroleerd…",
    certs_check: "Nu controleren",
    col_address: "Adres",
    col_expires: "Verloopt",
    col_issuer: "Uitgever",
    cert_self_signed: "zelfondertekend",
    cert_private_ca: "eigen CA (niet publiek vertrouwd)",
    update_packages: "Pakketten: {packages}",
    cert_left: "nog {days} dagen",
    cert_expired: "verlopen",
    f_certificate: "Certificaat",
    rule_certificate_expiring: "Certificaat verloopt",
    desc_certificate_expiring: "Certificaat van {host} geldig tot {date}",
    section_lifecycle: "Aankoop, garantie en documenten",
    f_purchase_date: "Aankoopdatum",
    f_purchased_from: "Gekocht bij",
    f_purchase_price: "Prijs",
    f_warranty_until: "Garantie tot",
    f_end_of_life: "Verwacht einde levensduur",
    f_support: "Ondersteuning",
    support_ended: "niet meer ondersteund",
    support_security_only: "alleen nog beveiligingsupdates",
    support_latest: "nieuwste {version}",
    f_manual: "Handleiding",
    f_manual_url: "Handleiding (link)",
    f_invoice: "Factuur",
    f_documents: "Documenten",
    f_notes: "Opmerkingen",
    notes_add: "Toevoegen",
    life_hint: "Vul je zelf in; niets overschrijft dit. {days} dagen voor het einde van de garantie komt er een waarschuwing (Instellingen → HomeCMDB → Configureren → Probleemregels).",
    life_none: "Nog geen aankoop- of garantiegegevens.",
    life_empty: "Geen apparaten met aankoop- of garantiegegevens in deze selectie. Open een apparaat en kies Bewerken bij “Aankoop, garantie en documenten”.",
    manual_upload: "Bestand uploaden",
    manual_remove: "Bestand verwijderen",
    manual_open: "Bestand openen",
    manual_link: "Link openen",
    manual_types: "PDF, afbeelding of tekst, hoogstens 15 MB. Opgeslagen in /config/homecmdb (manuals, invoices).",
    upload_manual: "Handleiding uploaden",
    upload_invoice: "Factuur uploaden",
    manual_uploading: "Bezig met uploaden…",
    warranty_left: "nog {days} dagen",
    warranty_ended: "verlopen",
    eol_reached: "bereikt",
    rule_warranty_expiring: "Garantie verloopt binnenkort",
    rule_end_of_life: "Einde levensduur",
    desc_warranty_expiring: "Garantie tot {date}",
    desc_end_of_life: "Verwacht einde levensduur {date}",
    bat_level: "Batterij",
    bat_type: "Type",
    bat_changed: "Gewijzigd",
    bat_none: "Geen apparaten met een batterij in deze selectie.",
    bat_unknown: "onbekend",
    bat_low_flag: "laag",
    bat_ok_flag: "ok",
    bat_threshold: "Waarschuwing bij {threshold}% of lager (Instellingen → HomeCMDB → Configureren → Probleemregels).",
    rule_battery_low: "Batterij bijna leeg",
    rule_supply_low: "Toner of inkt bijna op",
    rule_storage_problem: "Opslagprobleem",
    rule_internet_down: "Internetverbinding weg",
    desc_internet_down: "{name}",
    section_wan: "Internetverbinding",
    f_wan_interface: "Interface",
    f_wan_status: "Link",
    f_wan_ipv4: "WAN-IPv4",
    f_wan_ipv6: "WAN-IPv6",
    f_wan_gateway: "Gateway",
    f_wan_gateway_status: "Gatewaystatus",
    f_wan_delay: "Vertraging",
    f_wan_loss: "Pakketverlies",
    f_wan_ip: "WAN-IP",
    desc_storage_problem: "{name}",
    section_storage: "Opslag",
    f_filesystems: "Bestandssystemen",
    f_fs_used: "Gebruikt",
    f_fs_device: "Partitie",
    f_fs_type: "Type",
    f_fs_mount: "Gekoppeld op",
    f_fs_raid: "RAID-type",
    f_fs_health: "Status",
    f_disk_size: "Grootte",
    f_smart: "SMART-gezondheid",
    f_system_disk: "Systeemschijf",
    f_wearout: "Resterende levensduur (SSD)",
    f_disk_type: "Type",
    f_share_path: "Pad",
    f_share_protocols: "Gedeeld via",
    f_share_fs: "Bestandssysteem",
    f_share_access: "Toegang",
    share_guest: "gasten toegestaan",
    share_read_only: "alleen lezen",
    f_nfs_clients: "NFS-clients",
    desc_supply_low: "{name}",
    section_printer: "Printer",
    f_printer_status: "Status",
    f_page_count: "Paginateller",
    f_supplies: "Verbruiksartikelen",
    supply_some_left: "nog iets",
    pstatus_idle: "Gereed",
    pstatus_printing: "Bezig met afdrukken",
    pstatus_warmup: "Opwarmen",
    desc_battery_low: "{level}{type}",
    map_relayout: "Opnieuw indelen",
    map_system: "Systeem",
    map_all_systems: "Alle systemen",
    layer_network: "Netwerk",
    layer_devices: "Apparaatkoppelingen (Zigbee, hubs)",
    layer_hosting: "Draait op",
    layer_depends: "Afhankelijk van",
    map_focus: "Alleen de tak van het geselecteerde item",
    map_more: "Lagen en legenda",
    map_isolated: "Losse items tonen",
    map_fit: "Passend maken",
    map_loading: "Kaart laden…",
    map_empty: "Niets te tonen. Pas de filters aan of toon losse items.",
    map_failed: "De kaart kon niet worden geladen: {error}",
    map_help: "Klik op een item voor een korte samenvatting, dubbelklik voor details, rechtsklik (of lang indrukken) voor meer acties. Sleep de achtergrond of gebruik de schuifbalken om te verschuiven, scroll om te zoomen. Vervaagde items staan er voor de context (op weg naar router of host). Rand: groen online, gestreept offline, oranje/rood probleem.",
    legend_wifi: "wifi",
    legend_zigbee: "Zigbee/Z-Wave-mesh",
    legend_zigbee_weak: "zwakke Zigbee-verbinding (LQI < 80)",
    f_mesh_parent: "Zigbee via",
    f_mesh_role: "Zigbee-rol",
    f_mesh_neighbors: "Zigbee-buren",
    mesh_coordinator: "coördinator",
    mesh_router: "router",
    mesh_end_device: "eindapparaat",
    mesh_rel_parent: "ouder",
    mesh_rel_child: "kind",
    mesh_rel_sibling: "buur",
    mesh_rel_other: "anders",
    legend_runs_on: "draait op",
    legend_depends_on: "is afhankelijk van",
    col_name: "Naam",
    col_class: "Klasse",
    col_model: "Fabrikant / model",
    col_area: "Ruimte",
    col_ip: "IP-adres",
    col_status: "Status",
    col_last_seen: "Laatst gezien",
    col_source: "Bron",
    empty: "Geen items die aan deze filters voldoen.",
    loading: "Inventaris laden…",
    error: "Kon de inventaris niet laden: {error}",
    close: "Sluiten",
    open_device: "Apparaat openen in HA",
    open_config: "Webpagina van apparaat openen",
    section_general: "Algemeen",
    edit: "Bewerken",
    edit_hint: "Gewijzigde velden blijven jouw eigen waarde; bronnen overschrijven ze niet meer. Maak een veld leeg of gebruik ↺ om terug te gaan naar de automatische waarde.",
    reset_auto: "Terug naar automatisch",
    f_configuration_url: "Configuratie-URL",
    section_network: "Netwerk",
    section_ha: "Home Assistant",
    section_relations: "Relaties",
    f_ci_id: "CI-id",
    f_first_seen: "Eerst gezien",
    f_manufacturer: "Fabrikant",
    f_model: "Model",
    f_firmware: "Firmware",
    f_hardware_version: "Hardwareversie",
    f_icon: "Kaarticoon",
    icon_upload: "Afbeelding…",
    icon_uploaded: "eigen afbeelding",
    icon_for_class: "Dit icoon voor elk(e) {cls} gebruiken",
    icon_class_set: "Icoon gekozen voor elk(e) {cls}.",
    icon_class_reset: "Terug naar de automatische icoontjes",
    icon_hint: "Een icoonnaam zoals mdi:router-wireless (zie pictogrammers.com/library/mdi), een bestand onder /local/ of een eigen afbeelding (wordt 64×64). Leeg = automatisch.",
    icon_invalid: "Gebruik mdi:<naam>, een /local/-bestand of een afbeelding.",
    icon_bad_file: "Dit bestand is geen afbeelding.",
    f_serial_number: "Serienummer",
    f_area: "Ruimte",
    f_floor: "Verdieping",
    f_labels: "Labels",
    f_ip: "IP-adressen",
    f_hostname: "Hostnaam",
    f_connection: "Verbinding",
    f_access_point: "Access point",
    f_wifi_network: "Wifinetwerk",
    conn_wired: "bekabeld",
    conn_wireless: "draadloos",
    net_main: "hoofdnetwerk",
    net_guest: "gastnetwerk",
    net_iot: "IoT-netwerk",
    f_interfaces: "Interfaces",
    f_integrations: "Integraties",
    f_capabilities: "Mogelijkheden",
    f_present: "In Home Assistant",
    f_disabled: "Uitgeschakeld",
    yes: "ja",
    no: "nee",
    removed: "verwijderd",
    manual: "handmatig",
    rel_out: "{type} →",
    rel_in: "← {type}",
    no_relations: "Nog geen relaties.",
    cls_hardware: "Hardware",
    cls_network_device: "Netwerkapparaat",
    cls_iot_device: "Slim apparaat",
    cls_media_device: "Media-apparaat",
    cls_energy_device: "Energie-apparaat",
    cls_vehicle: "Voertuig",
    rel_reads: "leest uit",
    legend_reads: "leest uit (meter)",
    tr_p1: "P1-poort",
    tr_mbus: "M-Bus (via de elektriciteitsmeter)",
    section_energy: "Energie",
    f_energy_role: "Rol",
    f_protocol: "Protocol",
    f_equipment_id: "Equipment-id",
    f_meter_model: "Meter meldt",
    f_meter_code: "Metercode",
    f_phases: "Fasen",
    f_p1_connection: "P1-kabel",
    f_derived_from: "Bekend via",
    role_electricity_meter: "Elektriciteitsmeter (slimme meter)",
    role_gas_meter: "Gasmeter",
    role_water_meter: "Watermeter",
    role_heat_meter: "Warmtemeter",
    role_p1_reader: "P1-lezer",
    role_energy_monitor: "Energiemeter (tussenmeter, stekker)",
    role_solar_inverter: "Omvormer (zonnepanelen)",
    role_micro_inverter: "Micro-omvormer",
    role_solar_gateway: "Zonnepanelen-gateway (Envoy, DTU, ECU)",
    role_battery: "Thuisbatterij",
    role_battery_gateway: "Batterijgateway of -hub",
    f_battery_soc: "Laadniveau",
    f_battery_capacity: "Capaciteit",
    f_battery_health: "Batterijgezondheid",
    f_battery_cycles: "Laadcycli",
    role_ev_charger: "Laadpaal",
    role_meter_reader: "Uitlezer van slimme meter",
    role_ups: "Noodstroom (UPS)",
    f_ups_status: "Status",
    f_ups_runtime: "Tijd op accu",
    f_ups_load: "Belasting",
    f_ups_rating: "Vermogen",
    f_ups_battery_date: "Datum accu",
    cls_client: "Telefoon / computer",
    cls_hypervisor: "Hypervisor",
    cls_virtual_machine: "Virtuele machine",
    cls_container: "Container",
    cls_file_system: "Bestandssysteem",
    cls_operating_system: "Besturingssysteem",
    cls_application: "Applicatie",
    cls_service: "Service",
    cls_unknown: "Niet geclassificeerd",
    rel_connected_to: "verbonden met",
    rel_runs_on: "draait op",
    rel_part_of: "onderdeel van",
    rel_passthrough_to: "doorgegeven aan (passthrough)",
    rel_depends_on: "afhankelijk van",
    rel_only_advised: "Toon alleen aangeraden relaties",
    rel_advised: "Aangeraden",
    rel_others: "Overige",
    rel_help_runs_on: "Dit item draait op het gekozen item, zoals een applicatie op een virtuele machine.",
    rel_help_part_of: "Dit item is een onderdeel van het gekozen item, zoals een schijf in een computer.",
    rel_help_passthrough_to: "Dit stuk hardware is rechtstreeks aan één virtuele machine of container gegeven, die het dan als enige gebruikt. Bijvoorbeeld een netwerkkaart die is doorgegeven aan de router-VM.",
    rel_help_connected_to: "Dit item is verbonden met het gekozen item, via een kabel of draadloos, zoals een computer met een switch.",
    rel_help_depends_on: "Dit item werkt niet zonder het gekozen item, zoals een dienst zonder zijn applicatie.",
    rel_help_reads: "Dit item leest gegevens uit het gekozen item, zoals een computer uit een slimme meter.",
    add_relation: "Relatie toevoegen",
    remove_relation: "Relatie verwijderen",
    section_members: "Samengevoegd uit",
    split: "Loskoppelen",
    merge_with: "Samenvoegen met ander item",
    merge: "Samenvoegen",
    dismiss: "Niet hetzelfde",
    name_suggestions: "Betere namen ({count})",
    name_suggestions_hint: "Deze namen zeggen weinig. HomeCMDB is niet zeker van de betere naam, dus jij kiest.",
    name_use: "Deze naam gebruiken",
    name_keep: "Huidige naam houden",
    name_better: "Betere naam?",
    name_original: "Oorspronkelijke naam",
    name_restore: "Oorspronkelijke naam gebruiken",
    suggestions: "{count} mogelijke duplicaten",
    suggestions_hint: "Deze items lijken hetzelfde apparaat. Voeg ze samen, of markeer ze als verschillend.",
    action_failed: "Actie mislukt: {error}",
    match_manual: "door jou samengevoegd",
    match_mac: "zelfde MAC-adres",
    match_upnp: "zelfde UPnP-apparaat",
    match_bluetooth: "zelfde Bluetooth-adres",
    match_zigbee: "zelfde Zigbee-adres",
    match_serial_number: "zelfde serienummer",
    match_identifier: "zelfde apparaat-id",
    match_same_name: "zelfde naam",
    match_near_mac: "bijna hetzelfde MAC-adres",
    match_host_address: "de integratie gebruikt het IP-adres van dit apparaat",
    match_vm_address: "zelfde IP-adres als deze virtuele machine",
    match_zigbee_mac: "Zigbee-adres is afgeleid van dit MAC-adres",
    match_vendor_id: "zelfde apparaat-id (met voorvoegsel)",
    match_same_container: "zelfde naam op dezelfde server",
    match_same_disk: "zelfde schijf op dezelfde server",
    match_same_vm: "allebei het systeem in dezelfde virtuele machine",
    match_same_model: "zelfde fabrikant en model",
    match_online_together: "{count} keer op hetzelfde moment online of offline gegaan, op {days} dagen",
    match_host_model: "netwerknaam is het model",
    match_virtual_machine: "de virtuele machine waarin het draait",
    match_similar_name: "vergelijkbare naam, zelfde fabrikant",
    problems: "{count} problemen",
    problems_none: "Geen open problemen",
    history: "Historie",
    history_hide: "Historie verbergen",
    history_empty: "Nog geen problemen in de historie.",
    history_off: "Probleemhistorie staat uit (instellingen, Probleemregels en historie).",
    history_open: "nog open",
    history_line: "{opened} – {closed}",
    changes: "Wijzigingen",
    changes_recent: "Recente wijzigingen",
    changes_hide: "Wijzigingen verbergen",
    changes_empty: "Nog geen wijzigingen vastgelegd. Een nieuwe waarde telt pas als die 10 minuten blijft.",
    changes_off: "Wijzigingshistorie staat uit (instellingen, Modules en schijfgebruik).",
    change_added: "Toegevoegd aan de inventaris",
    change_removed: "Niet meer in de inventaris (samengevoegd of opgeruimd)",
    change_manual: "handmatig",
    f_mac: "MAC-adressen",
    f_relations: "Relaties",
    f_name: "Naam",
    f_ci_class: "Klasse",
    problems_ignored: "{count} genegeerd",
    show_ignored: "Toon genegeerde",
    hide_ignored: "Verberg genegeerde",
    rule_offline: "Offline",
    rule_new_device: "Nieuw apparaat op het netwerk",
    rule_ip_conflict: "IP-adresconflict",
    rule_ip_reused: "IP-adres opnieuw uitgedeeld, controleer dit",
    desc_offline_router: "Laatst gezien door de router {since}.",
    desc_offline_home_assistant: "Alle entiteiten onbeschikbaar (begonnen {since}).",
    offline_sleepy: "Slapend apparaat (batterij of Zigbee-eindapparaat): langere wachttijd.",
    desc_new_device: "Voor het eerst gezien {since}. Onbekend in Home Assistant.",
    desc_new_device_random: "{count} adressen van type {kind} met een privé (willekeurig) MAC-adres, waarvan nu {online} online. Telefoons, tablets en horloges wisselen zo'n adres af en toe, dus meestal zijn dit apparaten die je al kent. Gebundeld tot één melding; een nieuw adres opent hem opnieuw.{cleanup}",
    random_cleanup: " Adressen die wegblijven worden na {days} dag(en) opgeruimd.",
    and_more: "en nog {count}",
    random_mac: "Willekeurig adres",
    random_mac_title: "Privé (willekeurig) MAC-adres: het apparaat kan het wisselen. Wordt sneller opgeruimd als het weg is.",
    upstream: "Providernetwerk",
    upstream_title: "Alleen gezien op een internetaansluiting (WAN) van de router, bv. de tv-gateway van de provider: hoort niet bij het thuisnetwerk en wordt nooit als nieuw apparaat gemeld.",
    last_seen_unknown: "Onbekend",
    last_seen_via_network: "op het netwerk",
    last_seen_via_home_assistant: "via Home Assistant",
    port_scan: "Poortscan",
    port_scan_busy: "Poorten scannen…",
    port_scan_title: "Probeert ongeveer 45 gebruikelijke poorten van dit apparaat om te achterhalen wat het kan zijn. Er wordt niets verstuurd en niet ingelogd; een firewall of virusscanner kan het melden. Duurt meestal hoogstens zo'n 20 seconden.",
    section_port_scan: "Poortscan",
    ps_open: "Open poorten",
    ps_none: "Geen van de geprobeerde poorten staat open. Dat is normaal voor telefoons, tablets en veel kleine apparaten, dus het zegt weinig.",
    ps_silent: "Helemaal geen antwoord. Het apparaat slaapt misschien, is weg, of de firewall negeert alles.",
    ps_silent_online: "Het apparaat is online, maar negeert alle geprobeerde poorten. Veel telefoons en slimme apparaten doen dat, dus nog een keer scannen levert waarschijnlijk niets op.",
    ps_silent_offline: "Geen antwoord. Het apparaat was op dat moment offline; probeer het opnieuw als het online is.",
    ps_absent: "Niemand gebruikt dit adres nu, dus het apparaat staat uit of is weg. Probeer het opnieuw als het online is.",
    ps_at: "Gescand",
    ps_guess: "Aanname",
    ps_no_guess: "Deze poorten wijzen niet op één soort apparaat.",
    ps_likely: "Waarschijnlijk {kind}",
    ps_possible: "Mogelijk {kind}",
    ps_because: "vanwege open poort(en) {ports}",
    ps_use: "Klasse {class} gebruiken",
    ps_dismiss: "Klopt niet",
    ps_suggestions: "Herkend via poortscan ({count})",
    ps_suggestions_hint: "Een aanname op basis van de open poorten, geen feit. Er verandert niets tot jij kiest.",
    ps_kind_apple_mobile: "een iPhone of iPad",
    ps_kind_proxmox: "een Proxmox VE-server",
    ps_kind_mikrotik: "een router of switch van MikroTik",
    ps_kind_android_tv: "een tv of mediaspeler met Android TV / Google TV",
    ps_kind_samsung_tv: "een Samsung-tv",
    ps_kind_lg_tv: "een LG-tv",
    ps_kind_cast: "een Chromecast of ander Google Cast-apparaat",
    ps_kind_sonos: "een Sonos-speaker",
    ps_kind_heos: "een Denon- of Marantz-apparaat met HEOS",
    ps_kind_printer: "een printer",
    ps_kind_camera: "een camera of videorecorder",
    ps_kind_esphome: "een ESPHome-apparaat",
    ps_kind_tuya: "een Tuya-apparaat",
    ps_kind_home_assistant: "een machine waarop Home Assistant draait",
    ps_kind_windows: "een Windows-computer",
    ps_kind_nas: "een NAS",
    ps_kind_plex: "een mediaserver met Plex",
    ps_kind_roku: "een Roku-speler of -tv",
    ps_kind_mac: "een Mac",
    ps_kind_airplay: "een AirPlay-apparaat (Apple TV, HomePod, tv, Mac)",
    ps_kind_router_dns: "een router of DNS-server",
    ps_kind_mqtt: "een machine met een MQTT-broker",
    ps_kind_file_server: "een computer of NAS die bestanden deelt",
    ps_kind_linux: "een Linux-computer of -server",
    rediscover: "Opnieuw ontdekken",
    rediscovering: "Bezig met ontdekken…",
    rediscover_title: "Vraag de router en de koppelingen van dit item opnieuw, kijk of het op zijn adressen antwoordt en controleer het certificaat. Integraties in Home Assistant worden niet gevraagd te verversen (clouddiensten tellen verzoeken).",
    rediscover_reachable: "Antwoordt op {address}.",
    rediscover_no_answer: "Geen antwoord op {addresses} (slaapt misschien, of blokkeert alle poorten).",
    rediscover_no_address: "Geen IP-adres bekend, dus alleen de bronnen opnieuw gelezen.",
    rediscover_connections: "{count} koppeling(en) opnieuw gelezen.",
    rediscover_certificate: "Certificaat opnieuw gecontroleerd.",
    cert_cloud: "Beheerd door de fabrikant (cloud): niet gecontroleerd",
    desc_ip_conflict: "{ip} wordt door meer dan één apparaat gebruikt.",
    desc_ip_reused: "{ip} hoort volgens verschillende bronnen bij verschillende apparaten (hun MAC-adressen verschillen). HomeCMDB houdt ze apart. Controleer de DHCP-lease of reservering in je router.",
    reuse_leased: "eigenaar volgens de DHCP-lease",
    reuse_now: "gebruikt het adres nu",
    reuse_before: "gebruikte het adres eerder",
    reuse_reserved: "gereserveerd voor dit apparaat",
    f_former_ip: "Eerder gebruikte IP-adressen",
    last_seen_at: "laatst gezien {when}",
    last_seen_never: "nooit online gezien",
    desc_router_privileges: "De API-sleutel kan ook lezen: {privileges}. HomeCMDB leest alleen; gebruik een aparte gebruiker met alleen leesrechten (Instellingen → HomeCMDB → Configureren → Router legt uit hoe).",
    rule_vulnerability: "Bekende kwetsbaarheden",
    rule_connect_suggestion: "Inloggen levert meer informatie op",
    rule_connection_privileges: "Login heeft meer rechten dan nodig",
    rule_connection_failed: "Koppeling kon niet worden gelezen",
    desc_connection_failed: "{name} {host}: {error}",
    desc_connection_privileges: "De login kan ook: {privileges}. HomeCMDB leest alleen; geef een rol met alleen leesrechten (Instellingen → HomeCMDB → Configureren → Koppelingen legt uit hoe).",
    connect_proxmox: "Proxmox VE: met een API-token met alleen leesrechten ziet HomeCMDB de netwerkkaarten van elke VM en container, en welke hardware (bijv. netwerkkaarten) aan ze is doorgegeven.",
    connect_tplink_easy_smart: "TP-Link Easy Smart-switch: inloggen toont model, firmware en op welke poorten een kabel zit (en met welke snelheid).",
    connect_opnsense: "OPNsense: als routeradapter leest HomeCMDB de ARP-tabel en DHCP-leases (IP-adressen, online-status, onbekende apparaten).",
    connect_pfsense: "pfSense: als routeradapter leest HomeCMDB de ARP-tabel en DHCP-leases (IP-adressen, online-status, onbekende apparaten). Vraagt het REST API-pakket.",
    connect_openwrt: "OpenWrt: als routeradapter leest HomeCMDB hosts, de ARP-tabel, DHCP-leases en wifi-clients (IP-adressen, online-status, onbekende apparaten).",
    connect_unraid: "Unraid: met een koppeling (API-sleutel met alleen leesrechten) toont HomeCMDB de array, pools en schijven met hun gezondheid, gedeelde mappen, virtuele machines en containers.",
    connect_qnap: "QNAP: met een koppeling toont HomeCMDB de schijven en volumes met hun gezondheid en hoe vol ze zijn, gedeelde mappen en firmware-updates.",
    connect_portainer: "Portainer: met een koppeling leest HomeCMDB alle Docker-omgevingen daarin: containers met image, versie, status en poorten, en Compose-stacks, elk draaiend op hun Docker-host.",
    section_container: "Container",
    f_image: "Image",
    f_tag: "Tag",
    f_state: "Status",
    f_run_state_vm: "VM-status",
    f_run_state_container: "Containerstatus",
    run_running: "Draait",
    run_stopped: "Gestopt",
    run_paused: "Gepauzeerd",
    run_suspended: "Slaapstand",
    run_exited: "Gestopt",
    run_restarting: "Herstart",
    run_created: "Aangemaakt, niet gestart",
    run_dead: "Mislukt",
    run_removing: "Wordt verwijderd",
    f_project: "Compose-project",
    f_published_ports: "Gepubliceerde poorten",
    f_network_mode: "Netwerkmodus",
    f_os: "Besturingssysteem",
    connect_pi_hole: "Pi-hole: met een koppeling leest HomeCMDB de netwerktabel: elk apparaat dat er DNS vraagt, met MAC, IPv4- en IPv6-adressen en hostnamen. Vraagt niemand er meer iets, dan kan hij worden opgeruimd.",
    connect_adguard: "AdGuard Home: met een koppeling leest HomeCMDB hostnamen en, als het je DHCP-server is, elk apparaat met MAC en adres.",
    connect_technitium: "Technitium: als het je DHCP-server is, geeft een koppeling elk apparaat met MAC, adres en hostnaam.",
    connect_truenas: "TrueNAS: met een koppeling (API-sleutel met alleen leesrechten) toont HomeCMDB de schijven en pools met hun gezondheid, gedeelde mappen, virtuele machines, apps en updates.",
    connect_synology: "Synology: met een koppeling toont HomeCMDB de schijven (met gezondheid en resterende levensduur van SSD's), hoe vol elk volume is, gedeelde mappen, virtuele machines, containers en updates van DSM en pakketten.",
    connect_openmediavault: "openmediavault: met een koppeling toont HomeCMDB de schijven (met SMART-gezondheid), hoe vol elk bestandssysteem is en wachtende pakketupdates.",
    connect_unifi: "UniFi: de Home Assistant-integratie toont clients per access point en switchpoort.",
    connect_fritzbox: "FRITZ!Box: de Home Assistant-integratie toont verbonden apparaten en de internetverbinding.",
    connect_printer: "Printer: de integratie Internet Printing Protocol (IPP) toont inkt/toner en status.",
    connect_alarm_panel: "Alarmpaneel: kijk of er een Home Assistant-integratie of lokale API voor is, houd de firmware actueel en maak hem niet bereikbaar vanaf internet.",
    connect_ha_discovered: "Home Assistant heeft dit apparaat gevonden en kan het toevoegen met de integratie {name} (Instellingen > Apparaten en diensten, Ontdekt).",
    connect_ha_supported: "Dit apparaat lijkt ondersteund door de Home Assistant-integratie {name}, die nog niet is ingesteld.",
    connect_setup: "Instellen",
    connect_ignore_hint: "Niet nuttig? Negeer de suggestie.",
    advice_title: "Suggesties ({count})",
    f_connection_source: "Gelezen via login",
    f_switch_port: "Switchpoort",
    f_ports: "Poorten",
    port_down: "geen kabel",
    port_disabled: "uit",
    desc_vulnerability: "{count} bekende kwetsbaarheden voor {cpe}.",
    transport: "Verbinding",
    all_transports: "Alle verbindingen",
    tr_wifi: "Wifi",
    tr_ethernet: "Kabel",
    tr_thread: "Thread",
    tr_zigbee: "Zigbee",
    tr_zwave: "Z-Wave",
    tr_bluetooth: "Bluetooth",
    tr_other: "Overig",
    map_group: "Groeperen",
    map_group_title: "Zet kaders om items per verbindingstype, subnet (IP-reeks), routerinterface (met VLAN's: één per VLAN), ruimte, klasse of dienst.",
    map_group_none: "Geen",
    map_group_transport: "Verbindingstype",
    map_group_subnet: "Subnet",
    map_group_segment: "Routerinterface / VLAN",
    map_group_area: "Ruimte",
    map_group_ciClass: "Klasse",
    map_group_service: "Dienst",
    map_group_shared: "Meerdere diensten",
    map_arrange: "Indeling",
    map_arrange_title: "Clusters: elk knooppunt in het midden van zijn eigen items. Boom: vanaf de router naar rechts. Vrij: los verspreid, als een web.",
    map_arrange_clusters: "Clusters",
    map_arrange_tree: "Boom vanaf de router",
    map_arrange_free: "Vrij",
    map_group_other_transport: "Overig",
    map_group_other_subnet: "Geen IP-adres",
    map_group_other_segment: "Niet gezien door router",
    map_group_other_area: "Geen ruimte",
    map_group_other_ciClass: "Overig",
    map_group_other_service: "Niet bij een dienst",
    map_drag_branch: "Slepen met tak",
    map_drag_branch_title: "Een item slepen verplaatst ook alles wat eronder hangt. Gesleepte items houden hun plek tot je Opnieuw indelen kiest.",
    map_zoom_in: "Inzoomen",
    map_zoom_out: "Uitzoomen",
    map_menu_details: "Details",
    map_menu_center: "Hier centreren",
    map_menu_relations: "Relaties tonen",
    map_menu_focus: "Alleen deze tak",
    map_menu_hide: "Verbergen",
    map_menu_hide_branch: "Verbergen met alles eronder",
    map_menu_fold: "Alles eronder inklappen",
    map_menu_unfold: "Uitklappen",
    map_menu_unpin: "Gesleepte plek vergeten",
    map_menu_in_list: "Tonen in lijst",
    map_menu_clear: "Alles weer tonen",
    map_menu_show_hidden: "Verborgen items tonen ({n})",
    map_menu_more: "Meer acties",
    f_transport: "Verbonden via",
    show_stale: "Oude items tonen",
    stale: "oud",
    stale_title: "Langer weg dan de opruiminstelling; verborgen tenzij 'Oude items tonen' aan staat.",
    transient: "kort gezien",
    delete: "Verwijderen",
    investigate: "Onderzoeken",
    runbook: "Om te controleren",
    ai_ask: "Vraag AI",
    ai_busy: "AI denkt na…",
    ai_privacy: "De AI krijgt het probleem, dit apparaat (naam, model, IP, firmware), waar het aan hangt, recente wijzigingen en eerdere problemen; hij kan alleen antwoorden, niets veranderen.",
    ai_copy: "Kopieer voor Claude (of een andere AI)",
    ai_copied: "Gekopieerd ✓",
    ai_copy_hint: "Zet het probleem met de context op het klembord; plak het in de Claude-app of een andere AI-chat.",
    ai_answered_by: "De gekozen AI gaf een fout; antwoord van {agent} (zelfde integratie).",
    ai_any: "Elke AI-integratie van Home Assistant werkt hier, bijv. Anthropic (Claude, met een Anthropic-API-sleutel), OpenAI, Google of een lokale Ollama.",
    ai_none: "Geen AI ingesteld in Home Assistant. Voeg een AI-taak of gespreksagent toe (bijv. OpenAI, Google, Anthropic of een lokale Ollama) om hier een AI te vragen.",
    maintenance: "Onderhoud",
    maintenance_active: "nu actief",
    maintenance_hint: "Problemen die tijdens onderhoud beginnen, worden tegengehouden; zijn ze er daarna nog, dan openen ze. Geef een periode, een wekelijks schema of beide.",
    maintenance_name: "Wat (bijv. routerupdate)",
    maintenance_start: "Van",
    maintenance_end: "Tot",
    maintenance_weekly: "Of elke week (optioneel):",
    maintenance_hour: "Nu {n} uur onderhoud",
    maintenance_plan: "Plannen…",
    exc_conditions: "Alleen op bepaalde tijden of zolang… (optioneel)",
    exc_conditions_hint: "Zonder deze velden geldt de uitzondering altijd. Met dagen/tijden alleen dan (22:00–06:00 loopt over middernacht); met een entiteit alleen zolang die die status heeft.",
    exc_entity: "Entiteit",
    exc_state: "heeft status",
    exc_when: "zolang {entity} {state} is",
    time_from: "van",
    time_to: "tot",
    from_date: "vanaf {date}",
    day_0: "ma", day_1: "di", day_2: "wo", day_3: "do", day_4: "vr", day_5: "za", day_6: "zo",
    new_devices: "Nieuwe apparaten ({count})",
    confirm_all_new: "Alles bevestigen",
    confirmed: "Bevestigd",
    prio_high: "Hoog",
    prio_medium: "Middel",
    prio_low: "Laag",
    priority_title: "Prioriteit {priority} van 99: uit de ernst, het soort probleem en hoeveel apparaten van dit apparaat afhangen. Belangrijkste bovenaan.",
    transient_title: "Minder dan een dag gezien (een bezoeker, of een privé-MAC die wisselde); wordt eerder verborgen, zie de opruiminstelling.",
    rotating_mac: "wisselend MAC",
    previous_macs_note: "Gebruikt een wisselend privé-MAC-adres; {count} eerdere MAC-adres(sen) zijn in dit item samengevoegd.",
    f_previous_macs: "Eerdere MAC-adressen",
    class_reason: "geraden op {reason}",
    reason_hostname: "hostnaam",
    reason_name: "apparaatnaam",
    reason_vendor: "MAC-fabrikant",
    reason_model: "model",
    reason_random_mac: "privé (willekeurig) MAC-adres",
    reason_runs_apps: "programma's die erop draaien",
    section_cve: "Kwetsbaarheden (CVE)",
    cve_product: "Product (CPE)",
    cve_none: "Nog geen product gevonden.",
    cve_state_no_model: "Home Assistant kent geen model voor dit apparaat, dus er valt niets te zoeken. Vul het product (CPE) zelf in.",
    cve_state_not_applicable: "Niet gecontroleerd: dit apparaat heeft in Home Assistant geen firmwareversie en zit niet op het netwerk (bijvoorbeeld een tracker-tag of batterijsensor). Vul zelf een product (CPE) in om het toch te controleren.",
    cve_state_excluded: "Gemarkeerd als niet van toepassing: dit apparaat wordt niet op kwetsbaarheden gecontroleerd.",
    cve_not_applicable: "Niet van toepassing (dit apparaat niet controleren)",
    cve_state_pending: "Nog niet gezocht. Het zoeken loopt een paar minuten na de start en dagelijks, of nu met “Nu controleren”.",
    cve_nvd_notice: "This product uses the NVD API but is not endorsed or certified by the NVD. (Dit product gebruikt de NVD-API, maar is niet goedgekeurd of gecertificeerd door de NVD.)",
    cve_state_not_found: "De productlijst van NVD heeft geen product dat bij deze fabrikant en dit model past.",
    cve_searched: "Gezocht op: {terms}",
    cve_no_version: "Firmwareversie onbekend: alleen kwetsbaarheden die voor alle versies gelden worden gemeld.",
    cve_found_all: "{count} bekende kwetsbaarheden die voor alle versies gelden",
    cve_clean_all: "Geen bekende kwetsbaarheden die voor alle versies gelden.",
    cve_err_nvd_api_key: "NVD accepteert de API-sleutel niet (NVD meldt “Invalid apiKey”), dus HomeCMDB controleert nu zonder sleutel, wat langzamer is. Vraag een nieuwe sleutel aan, open de activeringslink in de e-mail van NVD en vul de nieuwe sleutel in.",
    cve_err_nvd_rate_limit: "NVD is druk of beperkt het aantal verzoeken. Probeer het later opnieuw.",
    cve_auto: "automatisch gevonden",
    cve_manual: "handmatig ingesteld",
    cve_pick: "Meerdere producten passen. Kies er een:",
    cve_search_title: "Zelf naar het product zoeken",
    cve_search_help: "Woorden: elk woord moet in de productnaam bij de NVD staan (bijv. “deco m5” of “hue bridge”); minder woorden vinden meer. Of een CPE-patroon met * voor elke waarde: cpe:2.3:h:tp-link:deco_* (h = hardware, o = firmware/besturingssysteem, a = software). Alleen je zoekopdracht gaat naar de NVD. Kies een resultaat om het voor dit apparaat te gebruiken.",
    cve_search_placeholder: "Woorden of cpe:2.3:o:fabrikant:product",
    cve_search: "Zoeken",
    cve_search_busy: "Zoeken…",
    cve_search_found: "{shown} van {total} resultaten; best passend eerst:",
    cve_search_none: "Niets gevonden. Probeer minder of andere woorden, of een CPE-patroon met *.",
    cve_current: "in gebruik",
    cve_set: "Opslaan",
    cve_clear: "Automatisch",
    cve_placeholder: "cpe:2.3:o:fabrikant:product",
    cve_found: "{count} bekende kwetsbaarheden voor versie {version}",
    cve_clean: "Geen bekende kwetsbaarheden voor versie {version}.",
    cve_check: "Nu controleren",
    cve_running: "Bezig met controleren…",
    cve_last: "Laatste controle {when}",
    cve_kev: "actief misbruikt",
    cve_epss: "{pct}% kans op misbruik",
    desc_update_available: "{title}: {installed} → {latest}",
    release_notes: "Release-opmerkingen",
    ignore_version: "Negeren tot de volgende versie",
    sev_info: "info",
    sev_warning: "waarschuwing",
    sev_error: "fout",
    ignore: "Negeren…",
    ignore_once: "Deze keer (tot het is opgelost)",
    ignore_exception: "Altijd voor dit apparaat en dit soort probleem",
    ignore_reason: "Reden (optioneel)",
    ignore_until: "Tot (optioneel)",
    ignore_device: "Apparaat",
    save: "Opslaan",
    cancel: "Annuleren",
    unignore: "Weer tonen",
    delete_exception: "Uitzondering verwijderen",
    status_ignored: "genegeerd",
    status_exception: "uitzondering",
    status_maintenance: "onderhoud",
    section_problems: "Problemen",
    section_exceptions: "Uitzonderingen",
    no_problems: "Geen problemen.",
    until: "tot {date}",
    with_problems: "Met problemen",
  },
};

// Classes that are software or HA-internal rather than a physical device.
const SOFTWARE_CLASSES = new Set([
  "business_service",
  "service",
  "application",
  "operating_system",
  "file_system",
]);

// A business service, or a service the user made depend on something (the
// server then lists what it needs in service_members).
const isService = (ci) =>
  ci.ci_class === "business_service" || (ci.ci_class === "service" && (ci.service_members || []).length > 0);

// Readable names for common integrations, when HA has none loaded.
const SYSTEM_NAMES = {
  zha: "Zigbee (ZHA)",
  hue: "Philips Hue",
  smartthings: "SmartThings",
  tuya: "Tuya",
  matter: "Matter",
  mqtt: "MQTT",
  hassio: "Home Assistant Supervisor",
  homeassistant_sky_connect: "Home Assistant Connect ZBT-1",
  tplink_deco: "TP-Link Deco",
  proxmoxve: "Proxmox VE",
  router: "Router",
};

// Relation types a user can add by hand.
const REL_TYPES = ["runs_on", "part_of", "passthrough_to", "connected_to", "depends_on", "reads"];

// Relations that make sense by hand: class of the item -> relation type ->
// classes of the other item. The first type is the default. Only advice: the
// form can show the rest too, and a class without an entry gets everything.
const DEVICES = ["hardware", "network_device", "iot_device", "media_device", "energy_device", "vehicle", "client"];
const HOSTS = ["virtual_machine", "container", "hypervisor", "operating_system", "hardware", "network_device", "media_device", "client"];
const SOFTWARE = ["application", "service", "container"];
const DEVICE_RELS = {
  connected_to: ["network_device", "hardware", "iot_device", "hypervisor"],
  part_of: DEVICES,
};
const SOFTWARE_RELS = {
  runs_on: [...HOSTS, "application"],
  depends_on: [...SOFTWARE, "virtual_machine", "file_system", ...DEVICES],
  part_of: ["application", "service"],
};
const HARDWARE_RELS = {
  ...DEVICE_RELS,
  part_of: [...DEVICES, "hypervisor"],
  passthrough_to: ["virtual_machine", "container"],
  reads: ["energy_device", "iot_device"],
};
const ADVISED_RELS = {
  business_service: {
    depends_on: ["business_service", ...SOFTWARE, "virtual_machine", "hypervisor", "operating_system", "file_system", ...DEVICES],
  },
  service: SOFTWARE_RELS,
  application: { ...SOFTWARE_RELS, reads: ["energy_device", "iot_device"] },
  container: SOFTWARE_RELS,
  operating_system: { runs_on: ["virtual_machine", "hypervisor", "hardware", "network_device", "media_device", "client"] },
  file_system: { part_of: ["hardware", "virtual_machine", "hypervisor"] },
  virtual_machine: { runs_on: ["hypervisor", "hardware", "application"], depends_on: ["service", "file_system", "virtual_machine"] },
  hypervisor: { runs_on: ["hardware", "network_device"], connected_to: ["network_device"] },
  hardware: HARDWARE_RELS,
  network_device: HARDWARE_RELS,
  iot_device: DEVICE_RELS,
  media_device: DEVICE_RELS,
  energy_device: DEVICE_RELS,
  vehicle: { connected_to: ["network_device", "energy_device"], part_of: DEVICES },
  client: DEVICE_RELS,
};

// All CI classes, for the "add device" form.
const CLASSES = [
  "hardware",
  "network_device",
  "iot_device",
  "media_device",
  "energy_device",
  "vehicle",
  "client",
  "hypervisor",
  "virtual_machine",
  "container",
  "file_system",
  "operating_system",
  "application",
  "service",
  "business_service",
  "unknown",
];

const STORAGE_KEY = "homecmdb-panel-filters";

// Websocket errors come as {code, message}, a bare number or an Error.
const WS_ERRORS = { 1: "connection failed", 2: "invalid login", 3: "connection lost", 4: "Home Assistant is not running" };
const errorText = (err) => {
  if (err == null) return "?";
  if (typeof err === "number") return WS_ERRORS[err] || `error ${err}`;
  if (typeof err === "string") return err;
  if (err.message) return err.message;
  if (err.error?.message) return err.error.message;
  if (err.code != null) return WS_ERRORS[err.code] || String(err.code);
  try {
    return JSON.stringify(err);
  } catch (e) {
    return String(err);
  }
};
const TRANSPORTS = ["wifi", "ethernet", "thread", "zigbee", "zwave", "bluetooth"];
// How the map can group items into boxes.
const MAP_GROUPS = {
  transport: (ci) => ci.transport || null,
  subnet: (ci) => ci.subnet || null,
  segment: (ci) => ci.network_segment || null,
  area: (ci) => ci.area || null,
  ciClass: (ci) => ci.ci_class,
  service: (ci) => {
    if (ci.ci_class === "business_service") return ci.ci_id;
    const services = ci.used_by_services || [];
    return services.length > 1 ? "shared" : services[0] || null;
  },
};
// Groups where an item without a value says so, instead of joining the
// group of most items below it.
const EXACT_GROUPS = new Set(["area", "service"]);

const DEFAULT_FILTERS = {
  search: "",
  view: "devices",
  ciClass: "",
  source: "",
  status: "",
  showRemoved: false,
  showDisabled: false,
  showStale: false,
  transport: "",
  sort: "name",
  desc: false,
  mode: "list",
  isolated: false,
  byTransport: false, // old setting, read once as mapGroup "transport"
  mapGroup: "", // "" or a key of MAP_GROUPS
  mapArrange: "clusters", // clusters, tree, free (ARRANGEMENTS in homecmdb-map.js)
  dragBranch: true,
  system: "",
  layers: ["network", "devices", "hosting", "depends"],
  focus: false,
  mapMore: false,
  relAdvised: true, // relation form: only the recommended choices
  problemsOpen: null, // null: folded (the default at every load)
};

const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

// Sort IPv4 addresses numerically, everything else as text.
const ipKey = (ip) =>
  /^\d+\.\d+\.\d+\.\d+$/.test(ip || "")
    ? ip.split(".").map((p) => p.padStart(3, "0")).join(".")
    : `~${ip || "~"}`;

// A container, also when it was merged into an item of another class.
const isContainer = (ci) => ci.ci_class === "container" || Boolean(ci.container?.image);

const statusOf = (ci) =>
  ci.online === true ? "online" : ci.online === false ? "offline" : "unknown";

const sourceOf = (ci) => {
  // A smart meter derived from its P1 reader counts as known in HA.
  const inHa = Boolean(ci.ha_device_id || ci.derived_from) && ci.present_in_ha;
  if (inHa && ci.present_in_network) return "both";
  if (ci.present_in_network) return "router";
  if (inHa) return "ha";
  if (ci.manual) return "manual";
  // Read from a device HomeCMDB logs in on (Proxmox, a switch), or made by
  // HomeCMDB itself from such data: present, not removed.
  if (ci.connection) return "connection";
  return "removed";
};

class HomeCMDBPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._cis = [];
    this._byId = new Map();
    this._relations = [];
    this._suggestions = [];
    this._problems = [];
    this._exceptions = [];
    this._maintenance = [];
    this._maintenanceActive = false;
    this._maintenanceForm = false;
    this._aiAgents = [];
    this._aiAgent = localStorage.getItem("homecmdb-ai-agent") || "";
    this._investigation = null; // {key, runbook, answer, busy, error}
    this._ignoreForm = null; // problem key whose ignore form is open
    this._showIgnored = false;
    this._selected = null;
    this._error = null;
    this._loaded = false;
    this._filters = { ...DEFAULT_FILTERS, ...this._loadFilters() };
    this._filters.problemsOpen = null; // problems always load folded
    if (this._filters.byTransport) {
      this._filters.mapGroup ||= "transport";
      this._filters.byTransport = false;
    }
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._lang = (hass.language || "en").startsWith("nl") ? "nl" : "en";
      this._renderShell();
      this._fetch();
      this._subscribe();
    }
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) menu.hass = hass;
  }

  set narrow(narrow) {
    this._narrow = narrow;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) menu.narrow = narrow;
  }

  disconnectedCallback() {
    this._unsubscribe?.then((unsub) => unsub()).catch(() => {});
    this._unsubscribe = null;
    document.removeEventListener("visibilitychange", this._onVisible);
    this._hass?.connection?.removeEventListener("ready", this._onReconnect);
  }

  connectedCallback() {
    if (this._hass && !this._unsubscribe) {
      this._subscribe();
      this._fetch();
    }
  }

  _listenForReturn() {
    // Back to the tab, or the connection came back: load fresh data.
    this._onVisible ??= () => {
      if (document.visibilityState === "visible" && this._hass) this._fetch();
    };
    this._onReconnect ??= () => {
      this._unsubscribe = null;
      this._subscribe();
      this._fetch();
    };
    document.removeEventListener("visibilitychange", this._onVisible);
    document.addEventListener("visibilitychange", this._onVisible);
    this._hass.connection.removeEventListener("ready", this._onReconnect);
    this._hass.connection.addEventListener("ready", this._onReconnect);
  }

  _t(key, vars = {}) {
    const text = TEXT[this._lang]?.[key] ?? TEXT.en[key] ?? key;
    return text.replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");
  }

  _className(cls) {
    const key = `cls_${cls}`;
    return TEXT.en[key] ? this._t(key) : cls;
  }

  _loadFilters() {
    try {
      return JSON.parse(localStorage.getItem(STORAGE_KEY)) || {};
    } catch (err) {
      return {};
    }
  }

  _saveFilters() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(this._filters));
    } catch (err) {
      // Private mode or full storage: filters just are not remembered.
    }
  }

  async _fetch() {
    try {
      const [data, problems] = await Promise.all([
        this._hass.callWS({ type: "homecmdb/inventory" }),
        this._hass.callWS({ type: "homecmdb/problems" }).catch(() => null),
        this._hass.callWS({ type: "homecmdb/ai/agents" }).then((r) => (this._aiAgents = r.agents || [])).catch(() => null),
        this._hass.callWS({ type: "homecmdb/cve/status" }).catch(() => null),
        this._hass.callWS({ type: "homecmdb/certs" }).catch(() => null),
        this._hass.callWS({ type: "homecmdb/ipam" }).catch(() => null),
      ]).then(([inv, probs, , cve, certs, ipam]) => {
        this._cve = cve;
        this._certs = certs;
        this._ipam = ipam;
        return [inv, probs];
      });
      this._problems = problems?.problems || [];
      this._exceptions = problems?.exceptions || [];
      this._maintenance = problems?.maintenance || [];
      this._maintenanceActive = !!problems?.maintenance_active;
      this._batteries = problems?.batteries || [];
      this._batteryThreshold = problems?.battery_threshold ?? 20;
      this._warrantyDays = problems?.warranty_days ?? 30;
      this._certDays = problems?.cert_days ?? 30;
      this._cis = data.cis;
      this._byId = new Map(data.cis.map((ci) => [ci.ci_id, ci]));
      this._relations = data.relationships;
      this._suggestions = data.suggestions || [];
      this._classIcons = data.class_icons || {};
      this._error = null;
      this._retries = 0;
    } catch (err) {
      // Usually the connection dropped while the tab was in the background.
      // Retry quietly a few times; keep showing the data we had.
      if ((this._retries || 0) < 4) {
        this._retries = (this._retries || 0) + 1;
        clearTimeout(this._retryTimer);
        this._retryTimer = setTimeout(() => this._fetch(), 1500 * this._retries);
        if (this._loaded && !this._error) return;
      }
      this._error = errorText(err);
    }
    this._loaded = true;
    this._renderClassOptions();
    this._renderTable();
    this._renderProblems();
    this._renderSuggestions();
    this._renderNames();
    this._renderPortScans();
    this._renderDetail();
  }

  async _scan(button) {
    button.disabled = true;
    button.textContent = this._t("scanning");
    const result = await this._action({ type: "homecmdb/scan" });
    button.disabled = false;
    button.textContent = this._t("scan_now");
    if (result?.router_ok === false) {
      const notice = this.shadowRoot.getElementById("notice");
      notice.textContent = this._t("scan_router_failed");
      notice.hidden = false;
    }
  }

  async _export(format) {
    const notice = this.shadowRoot.getElementById("notice");
    try {
      const res = await this._hass.callWS({ type: "homecmdb/export", format });
      const bytes = Uint8Array.from(atob(res.data), (c) => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: res.mime }));
      const link = document.createElement("a");
      link.href = url;
      link.download = res.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
    }
  }

  async _action(message) {
    const notice = this.shadowRoot.getElementById("notice");
    try {
      const result = await this._hass.callWS(message);
      notice.hidden = true;
      await this._fetch();
      return result;
    } catch (err) {
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
      return null;
    }
  }

  _matchText(reasons, detail) {
    return reasons.map((r) => (TEXT.en[`match_${r}`] ? this._t(`match_${r}`, detail) : r)).join(", ");
  }

  _openProblemCis() {
    return new Set(
      this._problems.filter((p) => p.status === "open" && !notCounted(p)).flatMap((p) => p.ci_ids),
    );
  }

  // Re-rendering must not throw away what the user is typing in a form.
  _keepForm(container, render) {
    const edit = container.querySelector("form.edit-form");
    const editState = edit && {
      key: edit.dataset.key,
      // Only what the user typed survives a live update; untouched fields show the new value.
      values: [...edit.querySelectorAll("[data-field]")].map((el) =>
        (el.tagName === "SELECT" ? el.selectedOptions[0]?.defaultSelected : el.value === el.defaultValue) ? null : el.value,
      ),
    };
    this._keepIgnoreForm(container, render);
    const again = editState && container.querySelector(`form.edit-form[data-key="${CSS.escape(editState.key)}"]`);
    if (!again) return;
    again.querySelectorAll("[data-field]").forEach((el, i) => {
      if (editState.values[i] !== null) el.value = editState.values[i];
    });
  }

  _keepIgnoreForm(container, render) {
    const form = container.querySelector("form.ignore-form");
    const state = form && {
      key: form.dataset.key,
      values: [...form.querySelectorAll("[data-field]")].map((el) => el.value),
      scope: form.querySelector("input[name=scope]:checked")?.value,
      days: [...form.querySelectorAll("[data-day]")].map((el) => el.checked),
      conditionsOpen: form.querySelector("details.conditions")?.open,
    };
    render();
    const again = state && container.querySelector(`form.ignore-form[data-key="${CSS.escape(state.key)}"]`);
    if (!again) return;
    again.querySelectorAll("[data-field]").forEach((el, i) => {
      el.value = state.values[i] ?? el.value;
    });
    const radio = again.querySelector(`input[name=scope][value="${state.scope}"]`);
    if (radio) radio.checked = true;
    again.querySelectorAll("[data-day]").forEach((el, i) => (el.checked = !!state.days[i]));
    const cond = again.querySelector("details.conditions");
    if (cond && state.conditionsOpen) cond.open = true;
  }

  _problemsOf(ciId) {
    return sortProblems(this._problems.filter((p) => p.ci_ids.includes(ciId)));
  }

  _problemItem(p, withNames) {
    const since = this._relative(p.since);
    const descKey =
      p.rule === "offline"
        ? `desc_offline_${p.details.source}`
        : p.rule === "new_device" && p.details.random_mac
        ? "desc_new_device_random"
        : `desc_${p.rule}`;
    const d = p.details;
    const sleepyNote = p.rule === "offline" && d.sleepy ? ` ${this._t("offline_sleepy")}` : "";
    const desc = LIFE_RULES.has(p.rule)
      ? `${this._t(descKey, { date: this._day(d.date) })} · ${this._lifeState(d.date, p.rule === "end_of_life")}`
      : p.rule === "certificate_expiring"
      ? `${this._t(descKey, { host: `${d.host}:${d.port}`, date: this._day(d.date) })} · ${this._certState(d.days)}${d.self_signed ? ` · ${this._t("cert_self_signed")}` : d.private_ca ? ` · ${this._t("cert_private_ca")}` : ""}`
      : p.rule === "connect_suggestion" && d.target === "ha_integration"
      ? this._t(d.source === "discovered" ? "connect_ha_discovered" : "connect_ha_supported", {
          name: d.integration_name || d.integration || "",
        })
      : p.rule === "connect_suggestion"
      ? (TEXT.en[`connect_${p.details.target}`] ? this._t(`connect_${p.details.target}`) : p.details.target)
      : TEXT.en[descKey]
      ? this._t(descKey, {
          since,
          ip: d.ip || "",
          title: d.title || d.entity_id || "",
          installed: d.installed_version || "?",
          latest: d.latest_version || "?",
          privileges: (d.privileges || []).join(", "),
          count: d.count ?? "",
          cpe: d.cpe || "",
          name: d.name || "",
          host: d.host || "",
          error: d.error || "",
          level: d.level != null ? `${d.level}%` : this._t("bat_low_flag"),
          type: d.battery_type ? ` (${d.battery_type})` : "",
          kind: d.class ? this._className(d.class) : "",
          online: d.online ?? 0,
          cleanup: d.cleanup_days
            ? this._t("random_cleanup", { days: d.cleanup_days })
            : "",
        }) + sleepyNote
      : "";
    const isUpdate = p.rule === "update_available";
    const many = p.ci_ids.length > NAMES_SHOWN + 1;
    const names = withNames
      ? (many ? p.ci_ids.slice(0, NAMES_SHOWN) : p.ci_ids)
          .map((id) => {
            const ci = this._byId.get(id);
            return `<button class="link" data-action="ci" data-value="${esc(id)}">${esc(ci?.name || id)}</button>`;
          })
          .join(", ") + (many ? ` ${esc(this._t("and_more", { count: p.ci_ids.length - NAMES_SHOWN }))}` : "")
      : "";
    const rule = TEXT.en[`rule_${p.rule}`] ? this._t(`rule_${p.rule}`) : p.rule;
    const status = p.status === "open" ? "" : ` <span class="badge">${esc(this._t(`status_${p.status}`))}</span>`;
    const summary =
      isUpdate && (d.release_summary || d.packages?.length)
        ? `<div class="sub">${esc(d.release_summary || this._t("update_packages", { packages: d.packages.slice(0, 8).join(", ") + (d.packages.length > 8 ? ", …" : "") }))}</div>`
        : "";
    const release =
      (isUpdate && /^https?:\/\//.test(d.release_url || "")
        ? `<a href="${esc(d.release_url)}" target="_blank" rel="noreferrer">${esc(this._t("release_notes"))}</a>`
        : "") + summary;
    let setup = "";
    if (p.rule === "connect_suggestion" && p.details.how !== "integration") {
      setup = `<a href="/config/integrations/integration/homecmdb">${esc(this._t("connect_setup"))}</a>`;
    } else if (p.rule === "connect_suggestion" && p.details.source === "discovered") {
      setup = `<a href="/config/integrations/dashboard">${esc(this._t("connect_setup"))}</a>`;
    } else if (p.rule === "connect_suggestion" && /^[a-z0-9_]+$/.test(p.details.integration || "")) {
      setup = `<a href="/config/integrations/dashboard/add?domain=${esc(p.details.integration)}">${esc(this._t("connect_setup"))}</a>`;
    }
    const reason = p.reason ? ` <span class="sub">— ${esc(p.reason)}</span>` : "";
    const hints = p.details.same_device || [];
    const sameDevice = hints.length
      ? this._t("conflict_same_device", { hints: hints.map((h) => this._t(`hint_${h}`)).join(", ") })
      : "";
    let buttons = "";
    if (p.status === "open" && this._ignoreForm !== p.key) {
      // Merging needs at least one Home Assistant device.
      const mergeable = p.ci_ids.some((id) => this._byId.get(id)?.ha_device_id);
      if (p.rule === "ip_conflict" && p.ci_ids.length === 2 && mergeable) {
        buttons = `<button class="link" data-action="merge-cis" data-value="${esc(p.ci_ids.join(","))}">${esc(this._t("conflict_merge"))}</button> `;
      }
      buttons += `<button class="link" data-action="ignore-form" data-value="${esc(p.key)}">${esc(this._t("ignore"))}</button>`;
      if (!ADVICE_RULES.has(p.rule)) {
        buttons += ` <button class="link" data-action="investigate" data-value="${esc(p.key)}">${esc(this._t("investigate"))}</button>`;
      }
    } else if (p.status === "ignored") {
      buttons = `<button class="link" data-action="unignore" data-value="${esc(p.key)}">${esc(this._t("unignore"))}</button>`;
    } else if (p.status === "exception") {
      buttons = `<button class="link" data-action="delete-exception" data-value="${esc(p.exception_id)}">${esc(this._t("delete_exception"))}</button>`;
    }
    const devices =
      p.ci_ids.length > 1
        ? `<label>${esc(this._t("ignore_device"))} <select data-field="ci_id">${p.ci_ids
            .map((id) => `<option value="${esc(id)}">${esc(this._byId.get(id)?.name || id)}</option>`)
            .join("")}</select></label>`
        : "";
    const form =
      this._ignoreForm === p.key
        ? `<form class="ignore-form" data-key="${esc(p.key)}">
            ${
              isUpdate
                ? `<label class="check"><input type="radio" name="scope" value="version" checked>${esc(this._t("ignore_version"))}</label>`
                : ""
            }
            <label class="check"><input type="radio" name="scope" value="once" ${isUpdate ? "" : "checked"}>${esc(this._t("ignore_once"))}</label>
            <label class="check"><input type="radio" name="scope" value="exception">${esc(this._t("ignore_exception"))}</label>
            ${devices}
            <input type="text" data-field="reason" placeholder="${esc(this._t("ignore_reason"))}">
            <label>${esc(this._t("ignore_until"))} <input type="date" data-field="until"></label>
            <details class="conditions"><summary>${esc(this._t("exc_conditions"))}</summary>
              <p class="sub">${esc(this._t("exc_conditions_hint"))}</p>
              <div>${this._dayBoxes()}</div>
              <label>${esc(this._t("time_from"))} <input type="time" data-field="from"></label>
              <label>${esc(this._t("time_to"))} <input type="time" data-field="to"></label>
              <label>${esc(this._t("exc_entity"))} <input type="text" data-field="entity_id" placeholder="input_boolean.vakantie"></label>
              <label>${esc(this._t("exc_state"))} <input type="text" data-field="state" placeholder="on"></label>
            </details>
            <div class="buttons">
              <button class="action" type="submit">${esc(this._t("save"))}</button>
              <button class="action secondary" type="button" data-action="ignore-cancel">${esc(this._t("cancel"))}</button>
            </div>
          </form>`
        : "";
    return `<li class="${p.status === "open" ? "" : "muted"}">
      <div><span class="prio ${priorityLevel(p)}" title="${esc(this._t("priority_title", { priority: p.priority || 0 }))}">${esc(this._t(`prio_${priorityLevel(p)}`))}</span>
        <span class="sev ${esc(p.severity)}">${esc(this._t(`sev_${p.severity}`))}</span>
        <strong>${esc(rule)}</strong>${names ? ` · ${names}` : ""}${status}${reason}</div>
      ${desc || release || setup ? `<div class="sub">${esc(desc)} ${release}${setup}</div>` : ""}
      ${sameDevice ? `<div class="sub">${esc(sameDevice)}</div>` : ""}
      ${(p.details.services || []).length ? `<div class="sub">${esc(this._t("svc_affects", { services: p.details.services.map((id) => this._byId.get(id)?.name || id).join(", ") }))}</div>` : ""}
      ${(p.details.clients || [])
        .map((c) => `<div class="sub">${esc(
          (p.rule === "ip_reused"
            ? [
                c.name,
                c.mac,
                this._t(c.leased ? "reuse_leased" : c.has_it_now ? "reuse_now" : "reuse_before"),
                c.reserved && !c.leased ? this._t("reuse_reserved") : "",
                c.online
                  ? this._t("online")
                  : c.last_seen
                    ? this._t("last_seen_at", { when: this._relative(c.last_seen) })
                    : this._t("last_seen_never"),
              ]
            : [c.mac, c.hostname, c.vendor, (c.seen_in || []).join("+"), c.random_mac ? this._t("hint_random_mac") : ""])
            .filter(Boolean)
            .join(" · "),
        )}</div>`)
        .join("")}
      ${buttons ? `<div class="buttons">${buttons}</div>` : ""}
      ${this._investigation?.key === p.key ? this._investigationBlock(p) : ""}
      ${form}
    </li>`;
  }

  _renderProblems() {
    const box = this.shadowRoot.getElementById("problems");
    if (!box) return;
    const sorted = sortProblems(this._problems);
    const advice = sorted.filter((p) => p.status === "open" && ADVICE_RULES.has(p.rule));
    const open = sorted.filter((p) => p.status === "open" && !notCounted(p));
    const news = sorted.filter((p) => p.status === "open" && NOTICE_RULES.has(p.rule));
    const ignored = sorted.filter((p) => p.status !== "open" && !NOTICE_RULES.has(p.rule));
    box.hidden = false;
    const remembered = this._filters.problemsOpen;
    const expanded = remembered ?? false;
    const shown = this._showIgnored ? [...open, ...ignored] : open;
    this._keepForm(box, () => (box.innerHTML = `<details ${expanded ? "open" : ""}>
      <summary class="${open.some((p) => p.severity === "error") ? "error" : ""}">${esc(
        open.length ? this._t("problems", { count: open.length }) : this._t("problems_none"),
      )}${ignored.length ? ` <span class="sub">(${esc(this._t("problems_ignored", { count: ignored.length }))})</span>` : ""}</summary>
      <ul class="problems">${shown.map((p) => this._problemItem(p, true)).join("")}</ul>
      ${
        ignored.length
          ? `<button class="link" data-action="toggle-ignored">${esc(this._t(this._showIgnored ? "hide_ignored" : "show_ignored"))}</button>`
          : ""
      }
      ${this._historyBlock("")} · ${this._changesBlock("")}
      ${this._maintenanceBlock()}
    </details>
    ${
      news.length
        ? `<details class="advice"><summary>${esc(this._t("new_devices", { count: news.length }))}</summary>
            <div class="buttons"><button class="link" data-action="confirm-new">${esc(this._t("confirm_all_new"))}</button></div>
            <ul class="problems">${news.map((p) => this._problemItem(p, true)).join("")}</ul></details>`
        : ""
    }
    ${
      advice.length
        ? `<details class="advice"><summary>${esc(this._t("advice_title", { count: advice.length }))}</summary>
            <ul class="problems">${advice.map((p) => this._problemItem(p, true)).join("")}</ul></details>`
        : ""
    }`));
  }

  // History of problems for all CIs ("") or one CI; fetched when opened.
  _historyBlock(ciId) {
    const open = this._historyFor === ciId;
    const button = `<button class="link" data-action="toggle-history" data-value="${esc(ciId)}">${esc(this._t(open ? "history_hide" : "history"))}</button>`;
    if (!open || !this._historyData) return button;
    const data = this._historyData;
    if (!data.enabled) return `${button}<p class="sub">${esc(this._t("history_off"))}</p>`;
    if (!data.entries.length) return `${button}<p class="sub">${esc(this._t("history_empty"))}</p>`;
    const items = data.entries.slice(0, ciId ? 20 : 100).map((e) => {
      const rule = TEXT.en[`rule_${e.rule}`] ? this._t(`rule_${e.rule}`) : e.rule;
      const when = this._t("history_line", {
        opened: this._absolute(e.opened),
        closed: e.closed ? this._absolute(e.closed) : this._t("history_open"),
      });
      const names = ciId ? "" : ` · ${esc(e.names.join(", "))}`;
      return `<li class="${e.closed ? "" : "sev-" + esc(e.severity)}"><div><strong>${esc(rule)}</strong>${names}</div><div class="sub">${esc(when)}</div></li>`;
    });
    return `${button}<ul class="members history">${items.join("")}</ul>`;
  }

  // Change history (IP, MAC, firmware, room...) for all CIs ("") or one CI.
  _changesBlock(ciId) {
    const open = this._changesFor === ciId;
    const label = open ? "changes_hide" : ciId ? "changes" : "changes_recent";
    const button = `<button class="link" data-action="toggle-changes" data-value="${esc(ciId)}">${esc(this._t(label))}</button>`;
    if (!open || !this._changesData) return button;
    const data = this._changesData;
    if (!data.enabled) return `${button}<p class="sub">${esc(this._t("changes_off"))}</p>`;
    if (!data.entries.length) return `${button}<p class="sub">${esc(this._t("changes_empty"))}</p>`;
    const items = data.entries.slice(0, ciId ? 50 : 100).map((e) => {
      const name = ciId ? "" : `${esc(this._byId.get(e.ci_id)?.name || e.name)} · `;
      let what;
      if (e.field === "exists") {
        what = `<strong>${esc(this._t(e.new ? "change_added" : "change_removed"))}</strong>`;
      } else {
        const key = TEXT.en[`f_${e.field}`] ? `f_${e.field}` : null;
        const label = key ? this._t(key) : e.field;
        const old = e.old === null || e.old === undefined ? "–" : this._changeValue(e.field, e.old);
        what = `<strong>${esc(label)}</strong>: ${esc(old)} → ${esc(this._changeValue(e.field, e.new))}`;
      }
      const manual = e.manual ? ` · ${esc(this._t("change_manual"))}` : "";
      return `<li><div>${name}${what}</div><div class="sub">${esc(this._absolute(e.ts))}${manual}</div></li>`;
    });
    return `${button}<ul class="members history">${items.join("")}</ul>`;
  }

  _changeValue(field, value) {
    const ciName = (id) => this._byId.get(id)?.name || id;
    if (field === "relations") {
      return value
        .map((r) => {
          const [type, to] = r.split("|");
          const key = `rel_${type}`;
          return `${TEXT.en[key] ? this._t(key) : type} ${ciName(to)}`;
        })
        .join(", ");
    }
    if (field === "access_point") return ciName(value);
    if (field === "connection" && TEXT.en[`conn_${value}`]) return this._t(`conn_${value}`);
    if (field === "ci_class") return TEXT.en[`cls_${value}`] ? this._t(`cls_${value}`) : value;
    if (typeof value === "boolean") return this._t(value ? "yes" : "no");
    return Array.isArray(value) ? value.join(", ") : String(value);
  }

  async _toggleChanges(ciId) {
    if (this._changesFor === ciId) {
      this._changesFor = undefined;
    } else {
      this._changesFor = ciId;
      this._changesData = null;
      const message = { type: "homecmdb/changes" };
      if (ciId) message.ci_id = ciId;
      try {
        this._changesData = await this._hass.callWS(message);
      } catch (err) {
        this._changesData = { enabled: true, entries: [] };
      }
    }
    this._renderProblems();
    this._renderDetail();
  }

  async _toggleHistory(ciId) {
    if (this._historyFor === ciId) {
      this._historyFor = undefined;
    } else {
      this._historyFor = ciId;
      this._historyData = null;
      const message = { type: "homecmdb/problems/history" };
      if (ciId) message.ci_id = ciId;
      try {
        this._historyData = await this._hass.callWS(message);
      } catch (err) {
        this._historyData = { enabled: true, entries: [] };
      }
    }
    this._renderProblems();
    this._renderDetail();
  }

  // Seen and fine: every open "new device" is ignored once (until it is
  // no longer new), in one go.
  async _confirmNew() {
    const keys = this._problems
      .filter((p) => p.status === "open" && NOTICE_RULES.has(p.rule))
      .map((p) => p.key);
    for (const key of keys) {
      await this._action({ type: "homecmdb/problems/ignore", key, scope: "once", reason: this._t("confirmed") });
    }
  }

  _onProblemClick(ev) {
    const target = ev.target.closest("[data-action]");
    if (!target) return false;
    const { action, value } = target.dataset;
    if (action === "ignore-form") this._ignoreForm = value;
    else if (action === "ignore-cancel") this._ignoreForm = null;
    else if (action === "toggle-ignored") this._showIgnored = !this._showIgnored;
    else if (action === "confirm-new") this._confirmNew();
    else if (action === "investigate") this._investigate(value, false);
    else if (action === "investigate-ai") this._investigate(value, true);
    else if (action === "investigate-close") this._investigation = null;
    else if (action === "investigate-copy") this._copyBrief();
    else if (action === "maintenance-form") this._maintenanceForm = true;
    else if (action === "maintenance-cancel") this._maintenanceForm = false;
    else if (action === "maintenance-delete") {
      this._action({ type: "homecmdb/problems/maintenance/delete", window_id: value });
    } else if (action === "maintenance-now") {
      const now = new Date();
      this._action({
        type: "homecmdb/problems/maintenance/add",
        name: this._t("maintenance"),
        start: now.toISOString(),
        end: new Date(now.getTime() + Number(value) * 60000).toISOString(),
      });
    }
    else if (action === "toggle-history") this._toggleHistory(value);
    else if (action === "toggle-changes") this._toggleChanges(value);
    else if (action === "unignore") this._action({ type: "homecmdb/problems/unignore", key: value });
    else if (action === "merge-cis") this._action({ type: "homecmdb/merge", ci_ids: value.split(",") });
    else if (action === "delete-exception") {
      this._action({ type: "homecmdb/problems/delete_exception", exception_id: value });
    } else return false;
    this._renderProblems();
    this._renderDetail();
    return true;
  }

  _investigationBlock(p) {
    const inv = this._investigation;
    const checks = (inv.runbook || []).map((c) => `<li>${esc(c)}</li>`).join("");
    const agents = this._aiAgents;
    const select = agents.length
      ? `<select data-field="ai-agent">${agents
          .map((a) => `<option value="${esc(a.entity_id)}" ${a.entity_id === this._aiAgent ? "selected" : ""}>${esc(a.name || a.entity_id)}</option>`)
          .join("")}</select>
         <button class="link" data-action="investigate-ai" data-value="${esc(p.key)}" ${inv.busy ? "disabled" : ""}>${esc(this._t(inv.busy ? "ai_busy" : "ai_ask"))}</button>
         <div class="sub">${esc(this._t("ai_privacy"))} ${esc(this._t("ai_any"))}</div>`
      : `<div class="sub">${esc(this._t("ai_none"))}</div>`;
    return `<div class="investigation">
      ${checks ? `<strong>${esc(this._t("runbook"))}</strong><ul>${checks}</ul>` : ""}
      <div>${select}</div>
      ${inv.brief ? `<div><button class="link" data-action="investigate-copy">${esc(this._t(inv.copied ? "ai_copied" : "ai_copy"))}</button> <span class="sub">${esc(this._t("ai_copy_hint"))}</span></div>` : ""}
      ${inv.showBrief ? `<textarea class="brief" readonly rows="8">${esc(inv.brief)}</textarea>` : ""}
      ${inv.error ? `<div class="warn">${esc(inv.error)}</div>` : ""}
      ${inv.answer && inv.answeredBy ? `<div class="sub">${esc(this._t("ai_answered_by", { agent: agents.find((a) => a.entity_id === inv.answeredBy)?.name || inv.answeredBy }))}</div>` : ""}
      ${inv.answer ? `<div class="pre ai-answer">${esc(inv.answer)}</div>` : ""}
      <button class="link" data-action="investigate-close">${esc(this._t("close"))}</button>
    </div>`;
  }

  // Put the problem with its context on the clipboard, for any AI app.
  // navigator.clipboard needs https; over http a selected text area is
  // copied, and stays visible to copy by hand if that fails too.
  async _copyBrief() {
    const inv = this._investigation;
    if (!inv?.brief) return;
    let ok = false;
    try {
      await navigator.clipboard.writeText(inv.brief);
      ok = true;
    } catch (err) {
      const area = document.createElement("textarea");
      area.value = inv.brief;
      area.style.position = "fixed";
      area.style.opacity = "0";
      this.shadowRoot.appendChild(area);
      area.select();
      try {
        ok = document.execCommand("copy");
      } catch (e) {
        ok = false;
      }
      area.remove();
    }
    this._investigation = { ...inv, copied: ok, showBrief: !ok };
    this._renderProblems();
    this._renderDetail();
  }

  async _investigate(key, withAi) {
    const box = this.shadowRoot.querySelector(".investigation select");
    if (withAi && box) {
      this._aiAgent = box.value;
      localStorage.setItem("homecmdb-ai-agent", this._aiAgent);
    }
    const keep = this._investigation?.key === key ? this._investigation : {};
    this._investigation = { ...keep, key, busy: withAi, error: null, answer: withAi ? null : keep.answer };
    this._renderProblems();
    this._renderDetail();
    try {
      const result = await this._hass.callWS({
        type: "homecmdb/problems/investigate",
        key,
        ...(withAi ? { agent: this._aiAgent || this._aiAgents[0]?.entity_id } : {}),
      });
      this._investigation = {
        key,
        brief: result.brief,
        copied: false,
        runbook: result.runbook,
        answer: result.answer || keep.answer || null,
        answeredBy: result.agent && result.agent !== this._aiAgent ? result.agent : null,
        busy: false,
      };
    } catch (err) {
      this._investigation = { ...this._investigation, busy: false, error: err?.message || String(err) };
    }
    this._renderProblems();
    this._renderDetail();
  }

  // Weekday check boxes (0 = Monday), used by exceptions and maintenance.
  _dayBoxes() {
    return [0, 1, 2, 3, 4, 5, 6]
      .map((d) => `<label class="check"><input type="checkbox" data-day="${d}">${esc(this._t(`day_${d}`))}</label>`)
      .join("");
  }

  _conditionsOf(form) {
    const get = (name) => form.querySelector(`[data-field="${name}"]`)?.value.trim() || "";
    const out = {};
    const days = [...form.querySelectorAll("[data-day]:checked")].map((el) => Number(el.dataset.day));
    if (days.length) out.days = days;
    for (const key of ["from", "to", "entity_id", "state"]) if (get(key)) out[key] = get(key);
    return out;
  }

  _conditionText(c) {
    const parts = [];
    if (c.days?.length) parts.push(c.days.map((d) => this._t(`day_${d}`)).join(", "));
    if (c.from && c.to) parts.push(`${c.from}–${c.to}`);
    if (c.start) parts.push(this._t("from_date", { date: this._absolute(c.start) }));
    if (c.end) parts.push(this._t("until", { date: this._absolute(c.end) }));
    if (c.entity_id) parts.push(this._t("exc_when", { entity: c.entity_id, state: c.state || "on" }));
    return parts.join(" · ");
  }

  // Maintenance windows: problems that start inside one are held back.
  _maintenanceBlock() {
    const items = this._maintenance
      .map((w) => `<li><div><strong>${esc(w.name || this._t("maintenance"))}</strong> <span class="sub">${esc(this._conditionText(w))}</span></div>
        <div class="buttons"><button class="link" data-action="maintenance-delete" data-value="${esc(w.id)}">${esc(this._t("delete"))}</button></div></li>`)
      .join("");
    const form = this._maintenanceForm
      ? `<form class="maintenance-form">
          <p class="sub">${esc(this._t("maintenance_hint"))}</p>
          <input type="text" data-field="name" placeholder="${esc(this._t("maintenance_name"))}">
          <label>${esc(this._t("maintenance_start"))} <input type="datetime-local" data-field="start"></label>
          <label>${esc(this._t("maintenance_end"))} <input type="datetime-local" data-field="end"></label>
          <p class="sub">${esc(this._t("maintenance_weekly"))}</p>
          <div>${this._dayBoxes()}</div>
          <label>${esc(this._t("time_from"))} <input type="time" data-field="from"></label>
          <label>${esc(this._t("time_to"))} <input type="time" data-field="to"></label>
          <div class="buttons">
            <button class="action" type="submit">${esc(this._t("save"))}</button>
            <button class="action secondary" type="button" data-action="maintenance-cancel">${esc(this._t("cancel"))}</button>
          </div>
        </form>`
      : `<button class="link" data-action="maintenance-now" data-value="60">${esc(this._t("maintenance_hour", { n: 1 }))}</button> ·
         <button class="link" data-action="maintenance-now" data-value="240">${esc(this._t("maintenance_hour", { n: 4 }))}</button> ·
         <button class="link" data-action="maintenance-form">${esc(this._t("maintenance_plan"))}</button>`;
    return `<div class="maintenance"><strong>${esc(this._t("maintenance"))}</strong>${
      this._maintenanceActive ? ` <span class="badge">${esc(this._t("maintenance_active"))}</span>` : ""
    } ${form}${items ? `<ul class="members">${items}</ul>` : ""}</div>`;
  }

  async _onMaintenanceSubmit(ev) {
    const form = ev.target.closest("form.maintenance-form");
    if (!form) return false;
    ev.preventDefault();
    const get = (name) => form.querySelector(`[data-field="${name}"]`)?.value.trim() || "";
    const message = { type: "homecmdb/problems/maintenance/add", name: get("name"), ...this._conditionsOf(form) };
    delete message.entity_id;
    delete message.state;
    // datetime-local has no time zone: send it with the browser's offset.
    for (const key of ["start", "end"]) if (get(key)) message[key] = new Date(get(key)).toISOString();
    const ok = await this._action(message);
    if (ok !== null) this._maintenanceForm = false;
    this._renderProblems();
    return true;
  }

  _onIgnoreSubmit(ev) {
    const form = ev.target.closest("form.ignore-form");
    if (!form) return;
    ev.preventDefault();
    const get = (name) => form.querySelector(`[data-field="${name}"]`)?.value || "";
    const message = {
      type: "homecmdb/problems/ignore",
      key: form.dataset.key,
      scope: form.querySelector("input[name=scope]:checked")?.value || "once",
      reason: get("reason").trim(),
    };
    if (message.scope === "exception") {
      if (get("ci_id")) message.ci_id = get("ci_id");
      if (get("until")) message.until = get("until");
      Object.assign(message, this._conditionsOf(form));
      if (message.entity_id && !message.state) message.state = "on";
    }
    this._ignoreForm = null;
    this._action(message);
  }

  _renderSuggestions() {
    const box = this.shadowRoot.getElementById("suggestions");
    if (!box) return;
    const items = this._suggestions.filter(
      (s) => this._byId.has(s.ci_a) && this._byId.has(s.ci_b),
    );
    box.hidden = !items.length;
    if (!items.length) return;
    const open = box.querySelector("details")?.open ? "open" : "";
    const name = (id) => {
      const ci = this._byId.get(id);
      const sub = [this._t(`cls_${ci.ci_class}`), ci.integrations.join(", "), ci.ip_addresses[0]].filter(Boolean).join(" · ");
      return `<button class="link" data-action="ci" data-value="${esc(id)}">${esc(ci.name)}</button>${
        sub ? ` <span class="sub">(${esc(sub)})</span>` : ""
      }`;
    };
    box.innerHTML = `<details ${open}>
      <summary>${esc(this._t("suggestions", { count: items.length }))}</summary>
      <p class="sub">${esc(this._t("suggestions_hint"))}</p>
      <ul class="suggestions">${items
        .map(
          (s) => `<li>
            <div>${name(s.ci_a)} ↔ ${name(s.ci_b)} <span class="badge">${esc(this._matchText([s.reason], s.detail))}</span></div>
            <div class="buttons">
              <button class="action" data-action="merge" data-a="${esc(s.ci_a)}" data-b="${esc(s.ci_b)}">${esc(this._t("merge"))}</button>
              <button class="action secondary" data-action="dismiss" data-a="${esc(s.ci_a)}" data-b="${esc(s.ci_b)}">${esc(this._t("dismiss"))}</button>
            </div>
          </li>`,
        )
        .join("")}</ul>
    </details>`;
  }

  /** Buttons to accept or turn down a name; either way it becomes the user's own. */
  _nameButtons(ci) {
    const button = (name, key, style) =>
      `<button class="action${style}" data-action="set-name" data-ci="${esc(ci.ci_id)}" data-value="${esc(name)}">${esc(this._t(key))}</button>`;
    return `<div class="buttons">${button(ci.name_suggestion, "name_use", "")}
      ${button(ci.name, "name_keep", " secondary")}</div>`;
  }

  _setName(ciId, name) {
    return this._action({ type: "homecmdb/set_overrides", ci_id: ciId, values: { name } });
  }

  _renderNames() {
    const box = this.shadowRoot.getElementById("names");
    if (!box) return;
    const items = this._cis.filter((ci) => ci.name_suggestion);
    box.hidden = !items.length;
    if (!items.length) return;
    const open = box.querySelector("details")?.open ? "open" : "";
    box.innerHTML = `<details ${open}>
      <summary>${esc(this._t("name_suggestions", { count: items.length }))}</summary>
      <p class="sub">${esc(this._t("name_suggestions_hint"))}</p>
      <ul class="suggestions">${items
        .map(
          (ci) => `<li>
            <div><button class="link" data-action="ci" data-value="${esc(ci.ci_id)}">${esc(ci.name)}</button> → <strong>${esc(ci.name_suggestion)}</strong></div>
            ${this._nameButtons(ci)}
          </li>`,
        )
        .join("")}</ul>
    </details>`;
  }

  _subscribe() {
    this._listenForReturn();
    // Refetch (debounced) whenever the backend reports a change.
    this._unsubscribe = this._hass.connection
      .subscribeMessage(() => {
        clearTimeout(this._refetchTimer);
        this._refetchTimer = setTimeout(() => this._fetch(), 500);
      }, { type: "homecmdb/subscribe" })
      .catch(() => () => {});
  }

  // --- Filtering and sorting ------------------------------------------------

  _visible() {
    const f = this._filters;
    const words = f.search.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = this._cis.filter((ci) => {
      const source = sourceOf(ci);
      if (!f.showRemoved && source === "removed") return false;
      if (!f.showDisabled && ci.disabled) return false;
      if (!f.showStale && ci.stale) return false;
      if (f.transport && ci.transport !== f.transport) return false;
      const software = SOFTWARE_CLASSES.has(ci.ci_class);
      if (f.view === "devices" && software) return false;
      if (f.view === "software" && !software) return false;
      if (f.ciClass && ci.ci_class !== f.ciClass) return false;
      if (f.source && source !== f.source) return false;
      if (f.status === "problems") {
        if (!this._openProblemCis().has(ci.ci_id)) return false;
      } else if (f.status && statusOf(ci) !== f.status) return false;
      if (words.length) {
        const hay = [
          ci.name,
          ci.original_name,
          ci.manufacturer,
          ci.model,
          ci.area,
          ci.hostname,
          ci.serial_number,
          ci.purchased_from,
          ci.notes,
          ci.wifi_network,
          this._byId.get(ci.access_point)?.name,
          this._className(ci.ci_class),
          this._runText(ci),
          ...ci.ip_addresses,
          ...ci.labels,
          ...ci.integrations,
          ...ci.interfaces.map((i) => i.address),
          ...(ci.previous_macs || []),
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!words.every((w) => hay.includes(w))) return false;
      }
      return true;
    });
    const key = {
      name: (ci) => (ci.name || "").toLowerCase(),
      class: (ci) => this._className(ci.ci_class).toLowerCase(),
      model: (ci) => `${ci.manufacturer || "~"} ${ci.model || ""}`.toLowerCase(),
      area: (ci) => (ci.area || "~").toLowerCase(),
      ip: (ci) => ipKey(ci.ip_addresses[0]),
      status: (ci) => ({ online: 0, offline: 1, unknown: 2 })[statusOf(ci)],
      last_seen: (ci) => ci.last_seen || "",
      source: (ci) => sourceOf(ci),
    }[f.sort] || ((ci) => ci.name);
    rows.sort((a, b) => {
      const ka = key(a);
      const kb = key(b);
      const cmp = ka < kb ? -1 : ka > kb ? 1 : 0;
      return f.desc ? -cmp : cmp;
    });
    return rows;
  }

  // --- Rendering --------------------------------------------------------------

  _renderShell() {
    const f = this._filters;
    const opt = (value, label, current) =>
      `<option value="${esc(value)}" ${value === current ? "selected" : ""}>${esc(label)}</option>`;
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <div class="header">
        <ha-menu-button></ha-menu-button>
        <div class="titles">
          <div class="title">${esc(this._t("title"))}</div>
          <span class="count" id="count"></span>
        </div>
        <div class="head-actions" id="head-actions">
          <button class="scan" id="add" title="${esc(this._t("add_title"))}">${esc(this._t("add_device"))}</button>
          <button class="scan" id="export-xlsx" title="${esc(this._t("export_title"))}">${esc(this._t("export_xlsx"))}</button>
          <button class="scan" id="export-csv" title="${esc(this._t("export_title"))}">${esc(this._t("export_csv"))}</button>
          <button class="scan" id="open-backup" title="${esc(this._t("backup_open_title"))}">${esc(this._t("backup_open"))}</button>
          <button class="icon" id="refresh" title="${esc(this._t("refresh"))}">⟳<span class="phone-only"> ${esc(this._t("refresh"))}</span></button>
        </div>
        <button class="scan" id="scan">${esc(this._t("scan_now"))}</button>
        <button class="icon phone-only" id="more" title="${esc(this._t("more_actions"))}" aria-label="${esc(this._t("more_actions"))}" aria-controls="head-actions" aria-expanded="false">⋮</button>
      </div>
      <div class="toolbar" id="toolbar">
        <div class="seg" id="mode">
          <button data-mode="list" class="${f.mode === "list" ? "on" : ""}">${esc(this._t("mode_list"))}</button>
          <button data-mode="map" class="${f.mode === "map" ? "on" : ""}">${esc(this._t("mode_map"))}</button>
          <button data-mode="batteries" class="${f.mode === "batteries" ? "on" : ""}">${esc(this._t("mode_batteries"))}</button>
          <button data-mode="lifecycle" class="${f.mode === "lifecycle" ? "on" : ""}">${esc(this._t("mode_lifecycle"))}</button>
          <button data-mode="ipam" class="${f.mode === "ipam" ? "on" : ""}">${esc(this._t("mode_ipam"))}</button>
          <button data-mode="services" class="${f.mode === "services" ? "on" : ""}">${esc(this._t("mode_services"))}</button>
          <button data-mode="certs" class="${f.mode === "certs" ? "on" : ""}">${esc(this._t("mode_certs"))}</button>
          <button data-mode="report" class="${f.mode === "report" ? "on" : ""}">${esc(this._t("mode_report"))}</button>
        </div>
        <input id="search" type="search" placeholder="${esc(this._t("search"))}" value="${esc(f.search)}">
        <button class="action secondary phone-only" id="filters-toggle" aria-controls="filters" aria-expanded="false"></button>
        <div class="filters" id="filters">
          <label>${esc(this._t("view"))}
            <select id="view">
              ${opt("devices", this._t("view_devices"), f.view)}
              ${opt("all", this._t("view_all"), f.view)}
              ${opt("software", this._t("view_software"), f.view)}
            </select>
          </label>
          <label>${esc(this._t("class"))}<select id="ciClass"></select></label>
          <label>${esc(this._t("source"))}
            <select id="source">
              ${opt("", this._t("all_sources"), f.source)}
              ${opt("both", this._t("source_both"), f.source)}
              ${opt("ha", this._t("source_ha"), f.source)}
              ${opt("router", this._t("source_router"), f.source)}
              ${opt("manual", this._t("source_manual"), f.source)}
              ${opt("connection", this._t("source_connection"), f.source)}
            </select>
          </label>
          <label>${esc(this._t("status"))}
            <select id="status">
              ${opt("", this._t("all_statuses"), f.status)}
              ${opt("online", this._t("online"), f.status)}
              ${opt("offline", this._t("offline"), f.status)}
              ${opt("unknown", this._t("unknown"), f.status)}
              ${opt("problems", this._t("with_problems"), f.status)}
            </select>
          </label>
          <label class="check"><input type="checkbox" id="showDisabled" ${f.showDisabled ? "checked" : ""}>${esc(this._t("show_disabled"))}</label>
          <label>${esc(this._t("transport"))}
            <select id="transport">
              ${opt("", this._t("all_transports"), f.transport)}
              ${TRANSPORTS.map((t) => opt(t, this._t(`tr_${t}`), f.transport)).join("")}
            </select>
          </label>
          <label class="check"><input type="checkbox" id="showRemoved" ${f.showRemoved ? "checked" : ""}>${esc(this._t("show_removed"))}</label>
          <label class="check" title="${esc(this._t("stale_title"))}"><input type="checkbox" id="showStale" ${f.showStale ? "checked" : ""}>${esc(this._t("show_stale"))}</label>
        </div>
      </div>
      <div class="notice error" id="notice" hidden></div>
      <form class="suggestion-box add-form" id="add-form" autocomplete="off" hidden>
        <strong>${esc(this._t("add_title"))}</strong>
        <div class="sub">${esc(this._t("add_help"))}</div>
        <div class="fields">
          <input name="name" required placeholder="${esc(this._t("add_name"))}">
          <select name="ci_class"></select>
          <input name="ip" autocomplete="off" placeholder="${esc(this._t("add_ip"))}">
          <input name="mac" autocomplete="off" placeholder="${esc(this._t("add_mac"))}">
          <input name="manufacturer" placeholder="${esc(this._t("f_manufacturer"))}">
          <input name="model" placeholder="${esc(this._t("f_model"))}">
        </div>
        <div class="buttons">
          <button class="action" type="submit">${esc(this._t("add_save"))}</button>
          <button class="action secondary" type="button" id="add-cancel">${esc(this._t("cancel"))}</button>
        </div>
      </form>
      <div class="suggestion-box problem-box" id="problems" hidden></div>
      <div class="suggestion-box" id="suggestions" hidden></div>
      <div class="suggestion-box" id="names" hidden></div>
      <div class="suggestion-box" id="port-scans" hidden></div>
      <div class="map-wrap" id="map-wrap" hidden>
        <div class="map-tools">
          <div class="filters" id="map-options">
          <label>${esc(this._t("map_system"))}<select id="system"></select></label>
          <label class="check"><input type="checkbox" id="focus" ${f.focus ? "checked" : ""}>${esc(this._t("map_focus"))}</label>
          <label title="${esc(this._t("map_arrange_title"))}">${esc(this._t("map_arrange"))}<select id="mapArrange">
            ${["clusters", "tree", "free"].map((a) => `<option value="${a}" ${f.mapArrange === a ? "selected" : ""}>${esc(this._t(`map_arrange_${a}`))}</option>`).join("")}
          </select></label>
          <label title="${esc(this._t("map_group_title"))}">${esc(this._t("map_group"))}<select id="mapGroup">
            ${["", ...Object.keys(MAP_GROUPS)].map((g) => `<option value="${g}" ${f.mapGroup === g ? "selected" : ""}>${esc(this._t(`map_group_${g || "none"}`))}</option>`).join("")}
          </select></label>
          <label class="check" title="${esc(this._t("map_drag_branch_title"))}"><input type="checkbox" id="dragBranch" ${f.dragBranch ? "checked" : ""}>${esc(this._t("map_drag_branch"))}</label>
          </div>
          <button class="action secondary" id="map-relayout">${esc(this._t("map_relayout"))}</button>
          <button class="action secondary" id="map-fit">${esc(this._t("map_fit"))}</button>
        </div>
        <details class="map-more" id="map-more" ${f.mapMore ? "open" : ""}>
          <summary>${esc(this._t("map_more"))}</summary>
          <div class="map-tools">
            <span class="layers" id="layers"></span>
            <label class="check"><input type="checkbox" id="isolated" ${f.isolated ? "checked" : ""}>${esc(this._t("map_isolated"))}</label>
          </div>
          <div class="map-tools"><span class="legend" id="legend"></span></div>
          <div class="sub map-help">${esc(this._t("map_help"))}</div>
        </details>
        <div class="map-status" id="map-status" hidden></div>
        <div class="map" id="map"></div>
      </div>
      <div class="content" id="list">
        <table>
          <thead><tr id="head"></tr></thead>
          <tbody id="rows"><tr><td class="empty" colspan="8">${esc(this._t("loading"))}</td></tr></tbody>
        </table>
      </div>
      <div class="scrim" id="scrim" hidden></div>
      <aside class="detail" id="detail" hidden></aside>
    `;
    const root = this.shadowRoot;
    const menu = root.querySelector("ha-menu-button");
    menu.hass = this._hass;
    menu.narrow = this._narrow;

    root.getElementById("refresh").addEventListener("click", () => this._fetch());
    root.getElementById("scan").addEventListener("click", (ev) => this._scan(ev.target));
    // On a phone these actions are in a menu behind the ⋮ button.
    const more = root.getElementById("more");
    const showMenu = (open) => {
      root.getElementById("head-actions").classList.toggle("open", open);
      more.setAttribute("aria-expanded", String(open));
    };
    more.addEventListener("click", () => showMenu(more.getAttribute("aria-expanded") !== "true"));
    root.addEventListener("click", (ev) => {
      if (!ev.target.closest("#more")) showMenu(false);
    });
    root.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") showMenu(false);
    });
    const filtersToggle = root.getElementById("filters-toggle");
    filtersToggle.addEventListener("click", () => {
      const open = filtersToggle.getAttribute("aria-expanded") !== "true";
      filtersToggle.setAttribute("aria-expanded", String(open));
      for (const id of ["filters", "map-options"]) root.getElementById(id).classList.toggle("open", open);
      this._fitHeight();
    });
    root.getElementById("mode").addEventListener("scroll", () => this._markTabs());
    root.getElementById("export-xlsx").addEventListener("click", () => this._export("xlsx"));
    root.getElementById("export-csv").addEventListener("click", () => this._export("csv"));
    const addForm = root.getElementById("add-form");
    root.getElementById("add").addEventListener("click", () => {
      addForm.querySelector("select").innerHTML = CLASSES.map(
        (c) => `<option value="${c}" ${c === "hardware" ? "selected" : ""}>${esc(this._className(c))}</option>`,
      ).join("");
      addForm.hidden = !addForm.hidden;
      if (!addForm.hidden) addForm.querySelector("input").focus();
    });
    root.getElementById("add-cancel").addEventListener("click", () => {
      addForm.reset();
      addForm.hidden = true;
    });
    addForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const data = Object.fromEntries(new FormData(addForm));
      const message = { type: "homecmdb/add_manual", name: data.name, ci_class: data.ci_class };
      for (const key of ["ip", "mac", "manufacturer", "model"]) {
        if (data[key].trim()) message[key] = data[key].trim();
      }
      const res = await this._action(message);
      if (res?.ci_id) {
        addForm.reset();
        addForm.hidden = true;
        this._select(res.ci_id);
      }
    });
    root.getElementById("search").addEventListener("input", (ev) => {
      this._setFilter("search", ev.target.value);
    });
    for (const id of ["view", "ciClass", "source", "status", "transport"]) {
      root.getElementById(id).addEventListener("change", (ev) => {
        this._setFilter(id, ev.target.value);
      });
    }
    const openMode = (mode) => {
      for (const b of root.querySelectorAll("#mode button")) b.classList.toggle("on", b.dataset.mode === mode);
      this._showActiveTab();
      if (mode === "report") this._report = null; // reload when opened
      this._setFilter("mode", mode);
    };
    root.getElementById("mode").addEventListener("click", (ev) => {
      const mode = ev.target.closest("button")?.dataset.mode;
      if (mode) openMode(mode);
    });
    root.getElementById("open-backup").addEventListener("click", () => openMode("report"));
    root.getElementById("map-relayout").addEventListener("click", () => this._map?.rearrange());
    root.getElementById("mapGroup").addEventListener("change", (ev) => this._setFilter("mapGroup", ev.target.value));
    root.getElementById("mapArrange").addEventListener("change", (ev) => {
      this._filters.mapArrange = ev.target.value;
      this._saveFilters();
      this._map?.arrangeAs(ev.target.value, this._mapViewKey());
    });
    root.getElementById("dragBranch").addEventListener("change", (ev) => {
      this._filters.dragBranch = ev.target.checked;
      this._saveFilters();
      if (this._map) this._map.dragBranch = ev.target.checked;
    });
    // Remember which boxes are folded in, and give the list or map the
    // rest of the screen so the page itself does not need to scroll.
    root.getElementById("map-more").addEventListener("toggle", (ev) => {
      this._filters.mapMore = ev.target.open;
      this._saveFilters();
      this._fitHeight();
    });
    // Only a click on the summary is the user's choice; re-rendering
    // the box also fires "toggle".
    root.getElementById("problems").addEventListener("click", (ev) => {
      const details = ev.target.closest("summary")?.parentElement;
      if (!details) return;
      setTimeout(() => {
        this._filters.problemsOpen = details.open;
        this._saveFilters();
        this._fitHeight();
      });
    });
    root.getElementById("suggestions").addEventListener("toggle", () => this._fitHeight(), true);
    root.getElementById("names").addEventListener("toggle", () => this._fitHeight(), true);
    root.getElementById("problems").addEventListener("toggle", () => this._fitHeight(), true);
    window.addEventListener("resize", () => {
      this._fitHeight();
      this._showActiveTab();
    });
    root.getElementById("system").addEventListener("change", (ev) => this._setFilter("system", ev.target.value));
    root.getElementById("layers").addEventListener("change", (ev) => {
      const layer = ev.target.dataset.layer;
      if (!layer) return;
      const set = new Set(this._filters.layers);
      if (ev.target.checked) set.add(layer);
      else set.delete(layer);
      this._setFilter("layers", [...set]);
    });
    root.getElementById("map-fit").addEventListener("click", () => this._map?.fit());
    for (const id of ["showRemoved", "showDisabled", "showStale", "isolated", "focus"]) {
      root.getElementById(id).addEventListener("change", (ev) => {
        this._setFilter(id, ev.target.checked);
      });
    }
    root.getElementById("head").addEventListener("click", (ev) => {
      const col = ev.target.closest("th")?.dataset.col;
      if (!col) return;
      if (this._filters.sort === col) this._filters.desc = !this._filters.desc;
      else Object.assign(this._filters, { sort: col, desc: false });
      this._saveFilters();
      this._renderTable();
    });
    root.getElementById("rows").addEventListener("click", (ev) => {
      if (ev.target.closest("[data-action=certs-check]")) {
        this._checkCerts();
        return;
      }
      if (this._onReportClick(ev)) return;
      const id = ev.target.closest("tr")?.dataset.ci;
      if (id) this._select(id);
    });
    root.getElementById("scrim").addEventListener("click", () =>
      this._select(this._filters.mode === "map" ? this._selected : null, { open: false }),
    );
    root.getElementById("problems").addEventListener("click", (ev) => {
      const target = ev.target.closest("[data-action]");
      if (target?.dataset.action === "ci") this._select(target.dataset.value);
      else this._onProblemClick(ev);
    });
    root.getElementById("problems").addEventListener("submit", (ev) => {
      if (ev.target.closest("form.maintenance-form")) this._onMaintenanceSubmit(ev);
      else this._onIgnoreSubmit(ev);
    });
    root.getElementById("rows").addEventListener("change", (ev) => {
      if (ev.target.id === "backup-file" && ev.target.files?.length) this._uploadBackup(ev.target.files[0]);
    });
    root.getElementById("detail").addEventListener("change", (ev) => {
      const kind = ev.target.dataset?.docKind;
      if (kind && ev.target.files?.length) this._uploadDoc(kind, ev.target.files[0]);
      if (ev.target.id === "icon-file") this._onIconFile(ev.target);
      if (["rel-type", "rel-target", "rel-advised"].includes(ev.target.id)) this._onRelationChange(ev.target);
    });
    root.getElementById("detail").addEventListener("input", (ev) => {
      if (ev.target.id !== "icon-text") return;
      let value = ev.target.value.trim();
      if (value.startsWith("mdi:")) value = value.toLowerCase();
      const form = ev.target.closest("form.edit-form");
      // An mdi name is shown as soon as it is complete enough to look up.
      if (!value || /^mdi:[a-z0-9-]{2,}$/.test(value) || value.startsWith("/")) this._setIconValue(form, value);
      else form.querySelector('[data-field="icon"]').value = value;
    });
    root.getElementById("detail").addEventListener("submit", (ev) => {
      if (ev.target.closest("form.edit-form")) this._onEditSubmit(ev);
      else this._onIgnoreSubmit(ev);
    });
    root.getElementById("suggestions").addEventListener("click", (ev) => {
      const target = ev.target.closest("[data-action]");
      if (!target) return;
      const { action, value, a, b } = target.dataset;
      if (action === "ci") this._select(value);
      else if (action === "merge") this._action({ type: "homecmdb/merge", ci_ids: [a, b] });
      else if (action === "dismiss") {
        this._action({ type: "homecmdb/dismiss_suggestion", ci_a: a, ci_b: b });
      }
    });
    root.getElementById("names").addEventListener("click", (ev) => {
      const target = ev.target.closest("[data-action]");
      if (!target) return;
      const { action, value, ci } = target.dataset;
      if (action === "ci") this._select(value);
      else if (action === "set-name") this._setName(ci, value);
    });
    root.getElementById("port-scans").addEventListener("click", (ev) => {
      const target = ev.target.closest("[data-action]");
      if (!target) return;
      if (target.dataset.action === "ci") this._select(target.dataset.value);
      else this._onPortScanClick(target);
    });
    root.getElementById("detail").addEventListener("click", (ev) => {
      const target = ev.target.closest("[data-action]");
      if (!target) return;
      if (this._onProblemClick(ev)) return;
      const { action, value } = target.dataset;
      if (action === "close") this._select(null);
      else if (action === "rediscover") this._rediscover(this._selected);
      else if (action === "port-scan") this._portScan(this._selected);
      else if (action.startsWith("ps-")) this._onPortScanClick(target);
      else if (action === "set-name") this._setName(target.dataset.ci, value);
      else if (action === "edit") {
        this._editing = this._selected;
        this._renderDetail();
        // The automatic icon shows once the icon rules are loaded.
        if (!iconsModule) loadIcons().then(() => this._editing && this._renderDetail()).catch(() => null);
      } else if (action === "edit-notes") {
        this._editing = `notes:${this._selected}`;
        this._renderDetail();
      } else if (action === "edit-life") {
        this._editing = `life:${this._selected}`;
        this._renderDetail();
      } else if (action === "doc-open") {
        this._openDoc(this._byId.get(this._selected), value);
      } else if (action === "doc-remove") {
        this._action({ type: "homecmdb/set_overrides", ci_id: this._selected, values: { [`${value}_file`]: null } });
      } else if (action === "edit-cancel") {
        this._editing = null;
        this._renderDetail();
      } else if (action === "icon-upload") {
        root.getElementById("icon-file")?.click();
      } else if (action === "class-icon-reset") {
        this._action({ type: "homecmdb/set_class_icon", ci_class: value, icon: null }).then(() => this._renderDetail());
      } else if (action === "edit-reset") {
        const input = root.querySelector(`form.edit-form [data-field="${value}"]`);
        if (input && input.tagName !== "SELECT") input.value = input.defaultValue;
        this._action({ type: "homecmdb/set_overrides", ci_id: this._selected, values: { [value]: null } });
      } else if (action === "ci") this._select(value);
      else if (action === "navigate") this._navigate(value);
      else if (action === "add-relation") {
        const to = root.getElementById("rel-target")?.value;
        const type = root.getElementById("rel-type")?.value;
        if (!to) return;
        if (this._relForm) this._relForm.target = "";
        this._action({ type: "homecmdb/add_relation", from_ci: this._selected, rel_type: type, to_ci: to });
      } else if (action === "remove-relation") {
        const [from, type, to] = JSON.parse(value);
        this._action({ type: "homecmdb/remove_relation", from_ci: from, rel_type: type, to_ci: to });
      } else if (action === "remove-manual") {
        const id = this._selected;
        this._select(null);
        this._action({ type: "homecmdb/remove_manual", ci_id: id });
      } else if (action === "remove-gone") {
        const id = this._selected;
        const name = this._byId.get(id)?.name || id;
        if (!window.confirm(this._t("remove_gone_confirm", { name }))) return;
        this._select(null);
        this._action({ type: "homecmdb/remove_gone", ci_id: id });
      } else if (action === "cve-set") {
        const cpe = (value || root.getElementById("cve-cpe")?.value || "").trim();
        if (cpe) this._action({ type: "homecmdb/cve/set_cpe", ci_id: this._selected, cpe });
      } else if (action === "cve-na") {
        this._action({ type: "homecmdb/cve/set_cpe", ci_id: this._selected, not_applicable: true });
      } else if (action === "cve-clear") {
        this._action({ type: "homecmdb/cve/set_cpe", ci_id: this._selected, cpe: null });
      } else if (action === "cve-check") {
        this._action({ type: "homecmdb/cve/check" });
      } else if (action === "cve-search") {
        this._cveSearchRun(root.getElementById("cve-query")?.value || "");
      } else if (action === "split") {
        this._action({ type: "homecmdb/split", ci_id: this._selected, record_id: value });
      } else if (action === "merge-with") {
        const other = root.getElementById("merge-target")?.value;
        if (!other) return;
        this._action({ type: "homecmdb/merge", ci_ids: [this._selected, other] }).then((res) => {
          if (res?.ci_id) this._select(res.ci_id);
        });
      }
    });
    this.shadowRoot.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && this._detailOpen) this._select(this._filters.mode === "map" ? this._selected : null, { open: false });
    });
    this._renderClassOptions();
    this._renderTable();
    requestAnimationFrame(() => this._showActiveTab());
  }

  // The tabs scroll sideways when they do not fit: keep the open one in view.
  _showActiveTab() {
    const tabs = this.shadowRoot.getElementById("mode");
    const box = tabs.getBoundingClientRect();
    const tab = tabs.querySelector("button.on")?.getBoundingClientRect();
    if (tab) tabs.scrollLeft += tab.left + tab.width / 2 - (box.left + box.width / 2);
    this._markTabs();
  }

  // Fade the side where more tabs are.
  _markTabs() {
    const tabs = this.shadowRoot.getElementById("mode");
    tabs.classList.toggle("more-left", tabs.scrollLeft > 2);
    tabs.classList.toggle("more-right", tabs.scrollLeft < tabs.scrollWidth - tabs.clientWidth - 2);
  }

  // The filters are folded on a phone: say how many are in use.
  _renderFilterCount() {
    const f = this._filters;
    const keys = ["view", "ciClass", "source", "status", "transport", "showDisabled", "showRemoved", "showStale"];
    if (f.mode === "map") keys.push("system", "focus");
    const count = keys.filter((key) => f[key] !== DEFAULT_FILTERS[key]).length;
    this.shadowRoot.getElementById("filters-toggle").textContent = this._t(count ? "filters_active" : "filters", { count });
  }

  _setFilter(key, value) {
    this._filters[key] = value;
    this._map?.invalidate();
    this._saveFilters();
    this._renderTable();
  }

  _renderClassOptions() {
    const select = this.shadowRoot.getElementById("ciClass");
    if (!select) return;
    const counts = new Map();
    for (const ci of this._cis) counts.set(ci.ci_class, (counts.get(ci.ci_class) || 0) + 1);
    const current = this._filters.ciClass;
    if (current) counts.set(current, counts.get(current) || 0);
    const classes = [...counts.keys()].sort((a, b) =>
      this._className(a).localeCompare(this._className(b)),
    );
    select.innerHTML =
      `<option value="">${esc(this._t("all_classes"))}</option>` +
      classes
        .map(
          (cls) =>
            `<option value="${esc(cls)}" ${cls === current ? "selected" : ""}>${esc(this._className(cls))} (${counts.get(cls)})</option>`,
        )
        .join("");
  }

  _renderTable() {
    const root = this.shadowRoot;
    const head = root.getElementById("head");
    if (!head) return;
    const f = this._filters;
    this._renderFilterCount();
    const cols = [
      ["name", "col_name", ""],
      ["class", "col_class", "wide"],
      ["model", "col_model", "wide"],
      ["area", "col_area", "wide"],
      ["ip", "col_ip", ""],
      ["status", "col_status", ""],
      ["last_seen", "col_last_seen", "wide"],
      ["source", "col_source", "wide"],
    ];
    head.innerHTML = cols
      .map(
        ([col, label, cls]) =>
          `<th data-col="${col}" class="${cls} ${f.sort === col ? "sorted" : ""}">${esc(this._t(label))}${
            f.sort === col ? (f.desc ? " ▾" : " ▴") : ""
          }</th>`,
      )
      .join("");

    const body = root.getElementById("rows");
    if (!this._loaded) return;
    if (this._error) {
      body.innerHTML = `<tr><td class="empty error" colspan="8">${esc(this._t("error", { error: this._error }))}</td></tr>`;
      root.getElementById("count").textContent = "";
      return;
    }
    const rows = this._visible();
    root.getElementById("count").textContent = this._t("count", {
      shown: rows.length,
      total: this._cis.length,
    });
    const mapMode = f.mode === "map";
    root.getElementById("list").hidden = mapMode;
    root.getElementById("map-wrap").hidden = !mapMode;
    requestAnimationFrame(() => this._fitHeight());
    if (mapMode) {
      this._renderMap(rows);
      return;
    }
    if (f.mode === "batteries") {
      this._renderBatteries(rows);
      return;
    }
    if (f.mode === "lifecycle") {
      this._renderLifecycle(rows);
      return;
    }
    if (f.mode === "ipam") {
      this._renderIpam();
      return;
    }
    if (f.mode === "services") {
      this._renderServices();
      return;
    }
    if (f.mode === "certs") {
      this._renderCerts(rows);
      return;
    }
    if (f.mode === "report") {
      this._renderReport();
      return;
    }
    if (!rows.length) {
      body.innerHTML = `<tr><td class="empty" colspan="8">${esc(this._t("empty"))}</td></tr>`;
      return;
    }
    const withProblems = this._openProblemCis();
    body.innerHTML = rows
      .map((ci) => {
        const status = statusOf(ci);
        const source = sourceOf(ci);
        const model = [ci.manufacturer, ci.model].filter(Boolean).join(" · ");
        return `<tr data-ci="${esc(ci.ci_id)}" class="${ci.ci_id === this._selected ? "selected" : ""} ${source === "removed" || ci.disabled ? "muted" : ""}">
          <td class="name">${withProblems.has(ci.ci_id) ? `<span class="warn" title="${esc(this._t("section_problems"))}">⚠</span> ` : ""}${esc(ci.name)}${ci.hostname && ci.hostname !== ci.name ? `<div class="sub">${esc(ci.hostname)}</div>` : ""}</td>
          <td class="wide">${esc(this._className(ci.ci_class))}</td>
          <td class="wide">${esc(model)}</td>
          <td class="wide">${esc(ci.area || "")}</td>
          <td class="mono">${this._ipCell(ci.ip_addresses)}</td>
          <td class="nowrap"><span class="dot ${status}"></span>${esc(this._statusText(ci))}</td>
          <td class="wide">${esc(this._relative(ci.last_seen))}</td>
          <td class="wide">${this._sourceBadges(source)}</td>
        </tr>`;
      })
      .join("");
  }

  // Every address; on a phone the first one and how many more there are.
  _ipCell([first = "", ...rest]) {
    const shown = esc(first).replaceAll(":", ":<wbr>"); // IPv6 may wrap
    if (!rest.length) return shown;
    return `${shown}<span class="wide">, ${esc(rest.join(", "))}</span><span class="phone-only sub"> +${rest.length}</span>`;
  }

  // Zigbee mesh: uplink (clickable), role and the best neighbours.
  _meshFields(ci) {
    if (!ci.mesh_role && !ci.mesh_parent) return "";
    const link = (id, extra) => {
      const other = this._byId.get(id);
      return `<button class="link" data-action="ci" data-value="${esc(id)}">${esc(other?.name || id)}</button>${extra ? ` ${esc(extra)}` : ""}`;
    };
    const lqi = (v) => (v != null ? `LQI ${v}` : "");
    let html = "";
    if (ci.mesh_parent) {
      html += `<dt>${esc(this._t("f_mesh_parent"))}</dt><dd>${link(ci.mesh_parent, lqi(ci.mesh_lqi))}</dd>`;
    }
    if (ci.mesh_role) {
      html += `<dt>${esc(this._t("f_mesh_role"))}</dt><dd>${esc(this._t(`mesh_${ci.mesh_role}`))}</dd>`;
    }
    const neighbors = (ci.mesh_neighbors || []).slice(0, 8);
    if (neighbors.length) {
      html += `<dt>${esc(this._t("f_mesh_neighbors"))}</dt><dd>${neighbors
        .map((n) => link(n.ci_id, [this._t(`mesh_rel_${n.relationship}`), lqi(n.lqi)].filter(Boolean).join(", ")))
        .join("<br>")}</dd>`;
    }
    return html;
  }

  _batteryText(ciId) {
    const b = (this._batteries || []).find((x) => x.ci_id === ciId);
    if (!b) return null;
    const value = b.level != null ? `${b.level}%` : b.low != null ? this._t(b.low ? "bat_low_flag" : "bat_ok_flag") : this._t("bat_unknown");
    return b.battery_type ? `${value} (${b.battery_type})` : value;
  }

  // Battery overview: the batteries of the CIs that the filters show,
  // emptiest first.
  _renderBatteries(rows) {
    const root = this.shadowRoot;
    const shown = new Set(rows.map((ci) => ci.ci_id));
    const items = (this._batteries || []).filter((b) => shown.has(b.ci_id));
    const threshold = this._batteryThreshold;
    root.getElementById("head").innerHTML = [
      ["col_name", ""],
      ["bat_level", ""],
      ["bat_type", "wide"],
      ["col_area", "wide"],
      ["bat_changed", "wide"],
    ]
      .map(([label, cls]) => `<th class="${cls}">${esc(this._t(label))}</th>`)
      .join("");
    root.getElementById("count").textContent = this._t("count", {
      shown: items.length,
      total: this._cis.length,
    });
    const body = root.getElementById("rows");
    if (!items.length) {
      body.innerHTML = `<tr><td class="empty" colspan="5">${esc(this._t("bat_none"))}</td></tr>`;
      return;
    }
    const note = `<tr><td class="sub" colspan="5">${esc(this._t("bat_threshold", { threshold }))}</td></tr>`;
    body.innerHTML = note + items
      .map((b) => {
        const ci = this._byId.get(b.ci_id);
        const level = b.level;
        const state =
          b.storage
            ? "ok" // a home battery may be empty
            : level != null
            ? level <= threshold / 4 ? "error" : level <= threshold ? "warn" : "ok"
            : b.low ? "warn" : b.low === false ? "ok" : "unknown";
        const text =
          level != null ? `${level}%` : b.low != null ? this._t(b.low ? "bat_low_flag" : "bat_ok_flag") : this._t("bat_unknown");
        const bar =
          level != null
            ? `<span class="bat-bar"><span class="bat-fill ${state}" style="width:${Math.max(0, Math.min(100, level))}%"></span></span>`
            : `<span class="dot ${state === "ok" ? "online" : state === "unknown" ? "unknown" : "offline"}"></span>`;
        return `<tr data-ci="${esc(b.ci_id)}" class="${b.ci_id === this._selected ? "selected" : ""}">
          <td class="name">${esc(ci?.name || b.ci_id)}</td>
          <td class="nowrap">${bar} <span class="bat-text ${state}">${esc(text)}</span></td>
          <td class="wide">${esc(b.battery_type || "")}</td>
          <td class="wide">${esc(ci?.area || "")}</td>
          <td class="wide">${esc(this._relative(b.last_changed))}</td>
        </tr>`;
      })
      .join("");
  }

  // Integrations as "systems" (ZHA, Hue, SmartThings, Tuya, Matter, ...),
  // most used first, with HA's own name for each when it is loaded.
  _fitHeight() {
    const root = this.shadowRoot;
    for (const id of ["list", "map"]) {
      const el = root.getElementById(id);
      if (!el || el.offsetParent === null) continue;
      const top = el.getBoundingClientRect().top;
      el.style.height = `${Math.max(320, window.innerHeight - top - 16)}px`;
    }
    this._map?.resize();
  }

  _renderSystems() {
    const select = this.shadowRoot.getElementById("system");
    const counts = new Map();
    for (const ci of this._cis) {
      for (const d of ci.integrations) counts.set(d, (counts.get(d) || 0) + 1);
    }
    const current = this._filters.system;
    if (current && !counts.has(current)) counts.set(current, 0);
    const name = (d) => this._hass?.localize?.(`component.${d}.title`) || SYSTEM_NAMES[d] || d;
    const options = [...counts.entries()]
      .sort((a, b) => b[1] - a[1] || name(a[0]).localeCompare(name(b[0])))
      .map(
        ([d, n]) =>
          `<option value="${esc(d)}" ${d === current ? "selected" : ""}>${esc(name(d))} (${n})</option>`,
      );
    const html = `<option value="">${esc(this._t("map_all_systems"))}</option>${options.join("")}`;
    if (select.dataset.html !== html) {
      select.innerHTML = html;
      select.dataset.html = html;
    }
  }

  _legend({ LEGEND_CLASSES, classColor }) {
    const swatch = (cls) =>
      `<span class="lg"><i style="background:${classColor(cls)}"></i>${esc(this._className(cls))}</span>`;
    const line = (style, color, key) =>
      `<span class="lg"><b style="border-top:2px ${style} ${color}"></b>${esc(this._t(key))}</span>`;
    return [
      ...LEGEND_CLASSES.filter((c) => !["application", "service"].includes(c)).map(swatch),
      line("dashed", "#42a5f5", "legend_wifi"),
      line("dashed", "#43a047", "legend_zigbee"),
      line("dashed", "#e53935", "legend_zigbee_weak"),
      line("solid", "#8d6e63", "legend_runs_on"),
      line("dotted", "#fb8c00", "legend_depends_on"),
      line("dotted", "#f9a825", "legend_reads"),
    ].join("");
  }

  async _renderMap(rows) {
    const root = this.shadowRoot;
    const status = root.getElementById("map-status");
    const severityRank = { error: 3, warning: 2, info: 1 };
    const worst = new Map();
    for (const p of this._problems) {
      if (p.status !== "open" || notCounted(p)) continue;
      for (const id of p.ci_ids) {
        if ((severityRank[p.severity] || 0) > (severityRank[worst.get(id)] || 0)) worst.set(id, p.severity);
      }
    }
    let map;
    let icons;
    try {
      [map, icons] = await Promise.all([loadMap(), loadIcons()]);
      // Icons not bundled come from Home Assistant's icon set (once each).
      await icons.prepareIcons([
        ...Object.values(this._classIcons || {}),
        ...this._cis.map((ci) => ci.icon).filter(Boolean),
      ]);
    } catch (err) {
      status.textContent = this._t("map_failed", { error: errorText(err) });
      status.hidden = false;
      return;
    }
    const legend = root.getElementById("legend");
    if (!legend.innerHTML) {
      legend.innerHTML = this._legend(map);
      root.getElementById("layers").innerHTML = map.LAYERS.map(
        (l) =>
          `<label class="check"><input type="checkbox" data-layer="${l}" ${this._filters.layers.includes(l) ? "checked" : ""}>${esc(this._t(`layer_${l}`))}</label>`,
      ).join("");
    }
    this._renderSystems();
    const system = this._filters.system;
    const shown = system ? rows.filter((ci) => ci.integrations.includes(system)) : rows;
    const elements = map.NetworkMap.graph(
      shown,
      this._byId,
      this._relations,
      (id) => worst.get(id),
      {
        isolated: this._filters.isolated,
        layers: new Set(this._filters.layers),
        focus: this._filters.focus ? this._selected : null,
        groupBy: MAP_GROUPS[this._filters.mapGroup] || null,
        groupExact: EXACT_GROUPS.has(this._filters.mapGroup),
        groupLabel: (key) => this._groupLabel(this._filters.mapGroup, key),
        iconOf: (ci) => icons.ciIconUrl(ci, this._classIcons),
      },
    );
    status.hidden = elements.length > 0;
    status.textContent = this._t("map_empty");
    if (!this._map) {
      this._map = new map.NetworkMap(root.getElementById("map"), {
        onSelect: (id, open) => this._select(id, { open }),
        onFocus: (id) => {
          this._selected = id;
          this._setFilter("focus", true);
          root.getElementById("focus").checked = true;
        },
        describe: (id) => this._mapDescribe(id),
        extraItems: (id) => this._mapExtraItems(id),
        t: (key, vars) => this._t(key, vars),
      });
    }
    this._map.dragBranch = this._filters.dragBranch;
    this._map.arrangement = this._filters.mapArrange;
    const css = getComputedStyle(this);
    try {
      await this._map.render(elements, {
        selected: this._selected,
        viewKey: this._mapViewKey(),
        textColor: css.getPropertyValue("--primary-text-color").trim() || "#212121",
        background: css.getPropertyValue("--card-background-color").trim() || "#ffffff",
        accent: css.getPropertyValue("--primary-color").trim() || "#03a9f4",
      });
    } catch (err) {
      console.error(err); // eslint-disable-line no-console
      status.textContent = this._t("map_failed", { error: errorText(err) });
      status.hidden = false;
    }
  }

  // Running, stopped, ... of a virtual machine or container.
  _runText(ci) {
    if (!ci.run_state) return "";
    return TEXT.en[`run_${ci.run_state}`] ? this._t(`run_${ci.run_state}`) : ci.run_state;
  }

  // The run state says more than online/offline. Both are shown when a VM
  // runs but the network does not see it.
  _statusText(ci) {
    const status = this._t(statusOf(ci));
    if (!ci.run_state) return status;
    if (ci.run_state === "running" && ci.online !== true) {
      return `${status} (${isContainer(ci) ? this._className("container") : "VM"}: ${this._runText(ci).toLowerCase()})`;
    }
    return this._runText(ci);
  }

  // Dragged positions are remembered per combination.
  _mapViewKey() {
    return `${this._filters.mapArrange}:${this._filters.mapGroup || "plain"}`;
  }

  _groupLabel(mode, key) {
    if (key === "other") return this._t(`map_group_other_${mode}`);
    if (mode === "transport") return TEXT.en[`tr_${key}`] ? this._t(`tr_${key}`) : this._t("tr_other");
    if (mode === "ciClass") return this._className(key);
    if (mode === "service") return key === "shared" ? this._t("map_group_shared") : this._byId.get(key)?.name || key;
    return key;
  }

  _mapDescribe(id) {
    const ci = this._byId.get(id);
    if (!ci) return null;
    const status = ci.online == null && !ci.run_state ? "" : this._statusText(ci);
    const sub = [this._className(ci.ci_class), ci.ip_addresses?.[0], ci.area, status].filter(Boolean).join(" · ");
    return { title: ci.name, sub };
  }

  _mapExtraItems(id) {
    const ci = this._byId.get(id);
    if (!ci) return [];
    const items = [];
    if (ci.ha_device_id && ci.present_in_ha) {
      items.push({ label: this._t("open_device"), run: () => this._navigate(`/config/devices/device/${ci.ha_device_id}`) });
    }
    if (ci.configuration_url && /^https?:\/\//.test(ci.configuration_url)) {
      items.push({ label: this._t("open_config"), run: () => window.open(ci.configuration_url, "_blank", "noreferrer") });
    }
    items.push({
      label: this._t("map_menu_in_list"),
      run: () => {
        this._filters.search = ci.name;
        const search = this.shadowRoot.getElementById("search");
        if (search) search.value = ci.name;
        for (const b of this.shadowRoot.querySelectorAll("#mode button")) b.classList.toggle("on", b.dataset.mode === "list");
        this._setFilter("mode", "list");
      },
    });
    return items;
  }

  _sourceBadges(source) {
    if (source === "removed") return `<span class="badge removed">${esc(this._t("removed"))}</span>`;
    if (source === "manual") return `<span class="badge">${esc(this._t("manual"))}</span>`;
    if (source === "connection") return `<span class="badge net">${esc(this._t("source_connection_badge"))}</span>`;
    const parts = [];
    if (source === "both" || source === "ha") parts.push('<span class="badge ha">HA</span>');
    if (source === "both" || source === "router") parts.push('<span class="badge net">Router</span>');
    return parts.join(" ");
  }

  _relative(iso) {
    if (!iso) return "";
    const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
    const rtf = new Intl.RelativeTimeFormat(this._lang, { numeric: "auto" });
    const abs = Math.abs(seconds);
    if (abs < 5400) return rtf.format(Math.round(seconds / 60), "minute");
    if (abs < 129600) return rtf.format(Math.round(seconds / 3600), "hour");
    return rtf.format(Math.round(seconds / 86400), "day");
  }

  _absolute(iso) {
    if (!iso) return "";
    return new Date(iso).toLocaleString(this._hass?.locale?.language || this._lang);
  }

  // open: also show the detail panel (the map selects without it; a double
  // click or "Details" opens it).
  _select(ciId, { open = true } = {}) {
    this._selected = ciId;
    this._detailOpen = Boolean(ciId) && open;
    for (const tr of this.shadowRoot.querySelectorAll("tr[data-ci]")) {
      tr.classList.toggle("selected", tr.dataset.ci === ciId);
    }
    if (this._filters.mode === "map" && this._filters.focus) {
      // Another branch, or back to the whole map.
      this._map?.invalidate();
      this._renderTable();
    } else this._map?.select(ciId);
    this._renderDetail();
  }

  _editForm(ci) {
    const fields = [
      ["name", "col_name"],
      ["ci_class", "class"],
      ["manufacturer", "f_manufacturer"],
      ["model", "f_model"],
      ["firmware", "f_firmware"],
      ["hardware_version", "f_hardware_version"],
      ["serial_number", "f_serial_number"],
      ["area", "f_area"],
      ["configuration_url", "f_configuration_url"],
    ];
    const rows = fields.map(([key, label]) => {
      const value = ci[key] ?? "";
      const input =
        key === "ci_class"
          ? `<select data-field="${key}">${CLASSES.map(
              (c) => `<option value="${esc(c)}" ${c === value ? "selected" : ""}>${esc(this._className(c))}</option>`,
            ).join("")}</select>`
          : `<input type="text" data-field="${key}" value="${esc(value)}">`;
      const reset =
        ci.sources[key] === "manual"
          ? `<button type="button" class="icon small" data-action="edit-reset" data-value="${key}" title="${esc(this._t("reset_auto"))}">↺</button>`
          : "";
      return `<label><span>${esc(this._t(label))}</span>${input}${reset}</label>`;
    });
    rows.push(this._iconField(ci));
    // Added by hand: its fixed IP address can be changed or cleared here.
    if (ci.manual) {
      const ip = ci.sources.ip_addresses === "manual" ? ci.ip_addresses[0] || "" : "";
      rows.push(
        `<label><span>${esc(this._t("add_ip"))}</span><input type="text" autocomplete="off" data-field="ip" data-orig="${esc(ip)}" value="${esc(ip)}"><span></span></label>`,
      );
    }
    return `<form class="edit-form" data-key="${esc(ci.ci_id)}">
      <p class="sub">${esc(this._t("edit_hint"))}</p>
      ${rows.join("")}
      <div class="buttons">
        <button type="submit" class="action">${esc(this._t("save"))}</button>
        <button type="button" class="action secondary" data-action="edit-cancel">${esc(this._t("cancel"))}</button>
      </div>
    </form>`;
  }

  // Map icon: an mdi name, a /local/ file or an uploaded picture, for this
  // item or for every item of its class.
  _iconField(ci) {
    const own = ci.icon || "";
    const classIcon = this._classIcons?.[ci.ci_class] || "";
    const shown = own || classIcon;
    const auto = iconsModule ? iconsModule.guessIcon(ci) : "mdi:help-circle-outline";
    const classReset = classIcon
      ? `<span class="sub">${esc(this._t("icon_class_set", { cls: this._className(ci.ci_class) }))}
          <button type="button" class="link" data-action="class-icon-reset" data-value="${esc(ci.ci_class)}">${esc(this._t("icon_class_reset"))}</button></span>`
      : "";
    const reset =
      ci.sources.icon === "manual"
        ? `<button type="button" class="icon small" data-action="edit-reset" data-value="icon" title="${esc(this._t("reset_auto"))}">↺</button>`
        : "";
    return `<label><span>${esc(this._t("f_icon"))}</span>
        <span class="icon-pick">
          <span class="icon-preview">${this._iconPreview(shown || auto)}</span>
          <input type="hidden" data-field="icon" value="${esc(own)}">
          <input type="text" id="icon-text" autocomplete="off" value="${esc(own.startsWith("data:") ? "" : own)}"
            placeholder="${esc(own.startsWith("data:") ? this._t("icon_uploaded") : shown || auto)}">
          <input type="file" id="icon-file" accept="image/png,image/jpeg,image/webp,image/svg+xml" hidden>
          <button type="button" class="action secondary" data-action="icon-upload">${esc(this._t("icon_upload"))}</button>
        </span>${reset}</label>
      <label class="check"><input type="checkbox" id="icon-for-class">${esc(this._t("icon_for_class", { cls: this._className(ci.ci_class) }))}</label>
      <p class="sub">${esc(this._t("icon_hint"))}</p>${classReset}`;
  }

  _iconPreview(icon) {
    if (/^(data:image\/png;base64,|\/)/.test(icon)) return `<img src="${esc(icon)}" alt="">`;
    return `<ha-icon icon="${esc(icon)}"></ha-icon>`;
  }

  _setIconValue(form, value, { uploaded = false } = {}) {
    const hidden = form.querySelector('[data-field="icon"]');
    const text = form.querySelector("#icon-text");
    hidden.value = value;
    if (uploaded) {
      text.value = "";
      text.placeholder = this._t("icon_uploaded");
    }
    const ci = this._byId.get(form.dataset.key);
    const fallback = (ci && (this._classIcons?.[ci.ci_class] || iconsModule?.guessIcon(ci))) || "";
    form.querySelector(".icon-preview").innerHTML = this._iconPreview(value || fallback);
  }

  async _onIconFile(input) {
    const form = input.closest("form.edit-form");
    const file = input.files?.[0];
    if (!form || !file) return;
    try {
      const icons = await loadIcons();
      this._setIconValue(form, await icons.shrinkImage(file), { uploaded: true });
    } catch (err) {
      const notice = this.shadowRoot.getElementById("notice");
      notice.textContent = this._t("icon_bad_file");
      notice.hidden = false;
    }
  }

  async _onEditSubmit(ev) {
    const form = ev.target.closest("form.edit-form");
    if (!form) return false;
    ev.preventDefault();
    const ci = this._byId.get(form.dataset.key);
    if (!ci) return true;
    const values = {};
    for (const el of form.querySelectorAll("[data-field]")) {
      const key = el.dataset.field;
      const value = el.value.trim();
      const orig = el.dataset.orig ?? String(ci[key] ?? "");
      if (value !== orig) values[key] = value || null;
    }
    // "For every item of this class": the icon goes to the class instead.
    if (form.querySelector("#icon-for-class")?.checked) {
      const icon = form.querySelector('[data-field="icon"]').value.trim();
      delete values.icon;
      if (icon) {
        const ok = await this._action({ type: "homecmdb/set_class_icon", ci_class: ci.ci_class, icon });
        if (ok === null) return true;
        if (ci.icon) values.icon = null; // the class icon shows on this item too
      }
    }
    if (values.icon && !(iconsModule?.validIcon(values.icon) ?? true)) {
      const notice = this.shadowRoot.getElementById("notice");
      notice.textContent = this._t("icon_invalid");
      notice.hidden = false;
      return true;
    }
    if (Object.keys(values).length) {
      const ok = await this._action({ type: "homecmdb/set_overrides", ci_id: ci.ci_id, values });
      if (ok === null) return true;
    }
    this._editing = null;
    this._renderDetail();
    return true;
  }

  _day(iso) {
    if (!iso) return "";
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString(this._hass?.locale?.language || this._lang);
  }

  _daysUntil(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    return Math.round((new Date(y, m - 1, d) - today) / 86400000);
  }

  // "nog 12 dagen" / "verlopen" (warranty) or "bereikt" (end of life).
  _lifeState(iso, eol = false) {
    if (!iso) return "";
    const days = this._daysUntil(iso);
    if (days > 0) return this._t("warranty_left", { days });
    return this._t(eol ? "eol_reached" : "warranty_ended");
  }

  _lifeClass(iso) {
    if (!iso) return "";
    const days = this._daysUntil(iso);
    return days <= 0 ? "error" : days <= (this._warrantyDays ?? 30) ? "warn" : "ok";
  }

  // Free-text remarks on any item (stored as the "notes" override).
  _notesSection(ci) {
    const editing = this._editing === `notes:${ci.ci_id}`;
    const head = `<h3>${esc(this._t("f_notes"))}${editing ? "" : ` <button class="link" data-action="edit-notes">${esc(this._t(ci.notes ? "edit" : "notes_add"))}</button>`}</h3>`;
    if (editing) {
      return `${head}<form class="edit-form" data-key="${esc(ci.ci_id)}">
        <textarea data-field="notes" rows="4">${esc(ci.notes ?? "")}</textarea>
        <div class="buttons">
          <button type="submit" class="action">${esc(this._t("save"))}</button>
          <button type="button" class="action secondary" data-action="edit-cancel">${esc(this._t("cancel"))}</button>
        </div>
      </form>`;
    }
    return ci.notes ? `${head}<p class="pre">${esc(ci.notes)}</p>` : head;
  }

  _energySection(ci, field) {
    if (!ci.energy_role) return "";
    const info = ci.energy || {};
    const from = ci.derived_from ? this._byId.get(ci.derived_from) : null;
    const number = (value) => Number(value).toLocaleString(this._hass?.language);
    const unit = (value, text) => (value ? `${number(value)}${text}` : null);
    return `<h3>${esc(this._t("section_energy"))}</h3>
      <dl>
        ${field("f_energy_role", this._t(`role_${ci.energy_role}`))}
        ${field("f_protocol", info.protocol)}
        ${field("f_equipment_id", info.equipment_id)}
        ${field("f_meter_code", info.meter_code)}
        ${field("f_phases", info.phases)}
        ${field("f_p1_connection", info.p1_connection)}
        ${field("f_meter_model", info.meter_model)}
        ${this._batteryText(ci.ci_id) ? "" : field("f_battery_soc", unit(info.battery_soc, "%"))}
        ${field("f_battery_capacity", unit(info.battery_capacity, " kWh"))}
        ${field("f_battery_health", unit(info.battery_health, "%"))}
        ${field("f_battery_cycles", unit(info.battery_cycles, ""))}
        ${field("f_ups_status", info.ups_status)}
        ${field("f_ups_runtime", unit(info.ups_runtime, " min"))}
        ${field("f_ups_load", unit(info.ups_load, "%"))}
        ${field("f_ups_rating", unit(info.ups_rating, " W"))}
        ${field("f_ups_battery_date", info.ups_battery_date)}
        ${from ? `<dt>${esc(this._t("f_derived_from"))}</dt><dd><button class="link" data-action="ci" data-value="${esc(from.ci_id)}">${esc(from.name)}</button></dd>` : ""}
      </dl>`;
  }

  _wanSection(ci, field) {
    const w = ci.wan || {};
    if (!Object.keys(w).length) return "";
    return `<h3>${esc(this._t("section_wan"))}</h3>
      <dl>
        ${field("f_wan_interface", w.interface)}
        ${field("f_wan_status", w.status)}
        ${field("f_wan_ipv4", w.ipv4)}
        ${field("f_wan_ipv6", w.ipv6)}
        ${field("f_wan_gateway", w.gateway)}
        ${field("f_wan_gateway_status", w.gateway_status)}
        ${field("f_wan_delay", w.delay_ms != null ? `${w.delay_ms} ms` : null)}
        ${field("f_wan_loss", w.loss_pct != null ? `${w.loss_pct}%` : null)}
      </dl>`;
  }

  _storageSection(ci, field) {
    const s = ci.storage || {};
    if (!Object.keys(s).length) return "";
    const size = (b) => (b == null ? "?" : b >= 1e12 ? `${(b / 1e12).toFixed(1)} TB` : `${Math.round(b / 1e9)} GB`);
    const fss = (s.filesystems || [])
      .map((f) => `${f.label || f.mountpoint || "?"} (${f.type || "?"}): ${f.used_percent ?? "?"}% · ${size(f.size)}`)
      .join("\n");
    return `<h3>${esc(this._t("section_storage"))}</h3>
      <dl>
        ${fss ? `<dt>${esc(this._t("f_filesystems"))}</dt><dd class="pre">${esc(fss)}</dd>` : ""}
        ${s.filesystem ? field("f_fs_used", `${s.filesystem.used_percent ?? "?"}% · ${size(s.filesystem.size)}`) : ""}
        ${s.filesystem ? field("f_fs_device", s.filesystem.device) : ""}
        ${s.filesystem ? field("f_fs_type", s.filesystem.type) : ""}
        ${s.filesystem ? field("f_fs_mount", s.filesystem.mountpoint) : ""}
        ${s.filesystem ? field("f_fs_raid", s.filesystem.raid) : ""}
        ${s.filesystem ? field("f_fs_health", s.filesystem.health) : ""}
        ${field("f_disk_size", s.size != null ? size(s.size) : null)}
        ${field("f_smart", s.smart)}
        ${field("f_wearout", s.wearout != null ? `${s.wearout}%` : null)}
        ${field("f_disk_type", s.type)}
        ${field("f_system_disk", s.system_disk ? this._t("yes") : null)}
        ${s.share ? field("f_share_path", s.share.path) : ""}
        ${s.share ? field("f_share_protocols", s.share.protocols) : ""}
        ${s.share ? field("f_share_fs", s.share.filesystem) : ""}
        ${s.share ? field("f_share_access", [s.share.guest ? this._t("share_guest") : null, s.share.read_only ? this._t("share_read_only") : null].filter(Boolean)) : ""}
        ${s.share ? field("f_nfs_clients", s.share.nfs_clients) : ""}
      </dl>`;
  }

  _printerSection(ci, field) {
    if (!(ci.supplies || []).length && ci.page_count == null) return "";
    const supplies = (ci.supplies || [])
      .map((s) => `${s.name}: ${s.level != null ? `${s.level}%` : s.some_left ? this._t("supply_some_left") : "?"}`)
      .join("\n");
    return `<h3>${esc(this._t("section_printer"))}</h3>
      <dl>
        ${field("f_printer_status", ci.printer_status ? this._t(`pstatus_${ci.printer_status}`) : null)}
        ${field("f_page_count", ci.page_count)}
        ${supplies ? `<dt>${esc(this._t("f_supplies"))}</dt><dd class="pre">${esc(supplies)}</dd>` : ""}
      </dl>`;
  }

  _containerSection(ci, field) {
    const info = ci.container || {};
    if (!Object.keys(info).length) return "";
    return `<h3>${esc(this._t("section_container"))}</h3>
      <dl>
        ${field("f_image", info.image)}
        ${field("f_tag", info.tag)}
        ${ci.run_state ? "" : field("f_state", info.state)}
        ${field("f_project", info.project)}
        ${field("f_published_ports", (info.ports || []).join(", "))}
        ${field("f_network_mode", info.network_mode)}
        ${field("f_os", info.os)}
      </dl>`;
  }

  // Release cycle from endoflife.date (module "end of support").
  _supportText(ci) {
    const s = ci.support;
    if (!s?.product) return "";
    const parts = [`${s.product} ${s.release || ""}`.trim()];
    if (s.is_eol) parts.push(this._t("support_ended"));
    else if (s.maintained === false) parts.push(this._t("support_security_only"));
    if (s.latest) parts.push(this._t("support_latest", { version: s.latest }));
    return `${esc(parts.join(" · "))} <a href="${esc(s.link)}" target="_blank" rel="noreferrer">endoflife.date</a>`;
  }

  _lifeSection(ci) {
    if (SOFTWARE_CLASSES.has(ci.ci_class) && !LIFE_FIELDS.some(([k]) => ci[k])) return "";
    const editing = this._editing === `life:${ci.ci_id}`;
    const head = `<h3>${esc(this._t("section_lifecycle"))}${editing ? "" : ` <button class="link" data-action="edit-life">${esc(this._t("edit"))}</button>`}</h3>`;
    if (editing) {
      const rows = LIFE_FIELDS.map(([key, label, type]) => {
        // A date found online is not copied into the form as if typed.
        const value = key === "end_of_life" && ci.sources?.end_of_life === "endoflife.date" ? "" : ci[key] ?? "";
        const input =
          type === "textarea"
            ? `<textarea data-field="${key}" rows="3">${esc(value)}</textarea>`
            : `<input type="${type}" data-field="${key}" value="${esc(value)}"${type === "number" ? ' step="0.01" min="0"' : ""}>`;
        return `<label><span>${esc(this._t(label))}</span>${input}</label>`;
      });
      return `${head}<form class="edit-form" data-key="${esc(ci.ci_id)}">
        <p class="sub">${esc(this._t("life_hint", { days: this._warrantyDays ?? 30 }))}</p>
        ${rows.join("")}
        <div class="buttons">
          <button type="submit" class="action">${esc(this._t("save"))}</button>
          <button type="button" class="action secondary" data-action="edit-cancel">${esc(this._t("cancel"))}</button>
        </div>
      </form>`;
    }
    const dd = (label, html) => (html ? `<dt>${esc(this._t(label))}</dt><dd>${html}</dd>` : "");
    const dated = (iso, eol) =>
      iso ? `${esc(this._day(iso))} <span class="bat-text ${this._lifeClass(iso)}">(${esc(this._lifeState(iso, eol))})</span>` : "";
    const price =
      ci.purchase_price != null
        ? esc(new Intl.NumberFormat(this._hass?.locale?.language || this._lang, { minimumFractionDigits: 2 }).format(ci.purchase_price))
        : "";
    const manual = [
      ci.manual_url && /^https?:\/\//.test(ci.manual_url)
        ? `<a href="${esc(ci.manual_url)}" target="_blank" rel="noreferrer">${esc(this._t("manual_link"))}</a>`
        : "",
      this._docLinks(ci, "manual"),
    ].filter(Boolean).join(" · ");
    const any = LIFE_FIELDS.some(([k]) => ci[k] != null && ci[k] !== "") || hasDoc(ci);
    return `${head}
      ${any ? "" : `<p class="sub">${esc(this._t("life_none"))}</p>`}
      <dl>
        ${dd("f_purchase_date", ci.purchase_date ? esc(this._day(ci.purchase_date)) : "")}
        ${dd("f_purchased_from", ci.purchased_from ? esc(ci.purchased_from) : "")}
        ${dd("f_purchase_price", price)}
        ${dd("f_warranty_until", dated(ci.warranty_until, false))}
        ${dd("f_end_of_life", dated(ci.end_of_life, true))}
        ${dd("f_support", this._supportText(ci))}
        ${dd("f_manual", manual)}
        ${dd("f_invoice", this._docLinks(ci, "invoice"))}
      </dl>
      <div class="merge">
        ${DOC_KINDS.map(
          ([kind]) => `<label class="action secondary file-pick">${esc(this._t(`upload_${kind}`))}
          <input type="file" data-doc-kind="${kind}" accept=".pdf,.png,.jpg,.jpeg,.webp,.txt" hidden></label>`,
        ).join("")}
        <span class="sub" id="manual-status">${esc(this._t("manual_types"))}</span>
      </div>`;
  }

  // Open / remove buttons for an uploaded document of one kind.
  _docLinks(ci, kind) {
    const name = ci[`${kind}_file`];
    if (!name) return "";
    return `<button class="link" data-action="doc-open" data-value="${kind}">${esc(name)}</button> <button class="link" data-action="doc-remove" data-value="${kind}">${esc(this._t("manual_remove"))}</button>`;
  }

  async _uploadDoc(kind, file) {
    const ciId = this._selected;
    const status = this.shadowRoot.getElementById("manual-status");
    const notice = this.shadowRoot.getElementById("notice");
    if (status) status.textContent = this._t("manual_uploading");
    try {
      const resp = await this._hass.fetchWithAuth(
        `/api/homecmdb/${kind}/${encodeURIComponent(ciId)}?name=${encodeURIComponent(file.name)}`,
        { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } },
      );
      if (!resp.ok) {
        let message = resp.statusText;
        try {
          message = (await resp.json()).message || message;
        } catch (_e) {
          /* not json */
        }
        throw new Error(message);
      }
      notice.hidden = true;
      await this._fetch();
    } catch (err) {
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
      if (status) status.textContent = this._t("manual_types");
    }
  }

  async _openDoc(ci, kind) {
    const name = ci?.[`${kind}_file`];
    if (!name) return;
    // Open the window first (popup blockers), then point it at a signed link.
    const win = window.open("", "_blank");
    try {
      const { path } = await this._hass.callWS({
        type: "auth/sign_path",
        path: `/api/homecmdb/${kind}/${encodeURIComponent(ci.ci_id)}/${encodeURIComponent(name)}`,
        expires: 300,
      });
      if (win) win.location = path;
      else window.location = path;
    } catch (err) {
      win?.close();
      const notice = this.shadowRoot.getElementById("notice");
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
    }
  }

  // Overview of purchase / warranty data for the CIs the filters show.
  _renderLifecycle(rows) {
    const root = this.shadowRoot;
    const items = rows
      .filter((ci) => LIFE_FIELDS.some(([k]) => ci[k] != null && ci[k] !== "") || hasDoc(ci))
      .sort((a, b) => (a.warranty_until || "9999").localeCompare(b.warranty_until || "9999") || a.name.localeCompare(b.name));
    root.getElementById("head").innerHTML = [
      ["col_name", ""],
      ["f_warranty_until", ""],
      ["f_end_of_life", "wide"],
      ["f_purchase_date", "wide"],
      ["f_purchased_from", "wide"],
      ["f_documents", "wide"],
    ]
      .map(([label, cls]) => `<th class="${cls}">${esc(this._t(label))}</th>`)
      .join("");
    root.getElementById("count").textContent = this._t("count", { shown: items.length, total: this._cis.length });
    const body = root.getElementById("rows");
    if (!items.length) {
      body.innerHTML = `<tr><td class="empty" colspan="6">${esc(this._t("life_empty"))}</td></tr>`;
      return;
    }
    const dated = (iso, eol) =>
      iso ? `${esc(this._day(iso))}<div class="sub bat-text ${this._lifeClass(iso)}">${esc(this._lifeState(iso, eol))}</div>` : "";
    body.innerHTML = items
      .map(
        (ci) => `<tr data-ci="${esc(ci.ci_id)}" class="${ci.ci_id === this._selected ? "selected" : ""}">
          <td class="name">${esc(ci.name)}</td>
          <td class="nowrap">${dated(ci.warranty_until, false)}</td>
          <td class="wide nowrap">${dated(ci.end_of_life, true)}</td>
          <td class="wide">${esc(this._day(ci.purchase_date))}</td>
          <td class="wide">${esc(ci.purchased_from || "")}</td>
          <td class="wide">${ci.manual_file || ci.manual_url ? "📄" : ""}${ci.invoice_file ? "🧾" : ""}</td>
        </tr>`,
      )
      .join("");
  }

  // IP overview: per subnet a summary row with free blocks, then every
  // address. Only the search box filters (an address is not always a CI).
  _renderIpam() {
    const root = this.shadowRoot;
    const body = root.getElementById("rows");
    root.getElementById("head").innerHTML = [
      ["col_ip", ""],
      ["col_name", ""],
      ["col_mac", "wide"],
      ["col_assignment", "wide"],
      ["status", ""],
    ]
      .map(([label, cls]) => `<th class="${cls}">${esc(this._t(label))}</th>`)
      .join("");
    const ipam = this._ipam;
    const note = (key) => `<tr><td class="empty" colspan="5">${esc(this._t(key))}</td></tr>`;
    if (!ipam?.enabled) {
      root.getElementById("count").textContent = "";
      body.innerHTML = note("ipam_off");
      return;
    }
    const q = (this._filters.search || "").trim().toLowerCase();
    const match = (a) =>
      !q || [a.ip, a.name, a.mac, a.hostname].some((v) => v && v.toLowerCase().includes(q));
    let shown = 0;
    let html = ipam.router ? "" : `<tr><td class="sub" colspan="5">${esc(this._t("ipam_no_router"))}</td></tr>`;
    for (const net of ipam.subnets || []) {
      const addrs = (net.addresses || []).filter(match);
      if (q && !addrs.length) continue;
      shown += addrs.length;
      const prefix = (net.subnet || "").endsWith("/24") ? net.subnet.split(".").slice(0, 3).join(".") + "." : null;
      const short = (ip) => (prefix && ip.startsWith(prefix) ? ip.slice(prefix.length) : ip);
      const freeRanges = net.free_ranges || [];
      const ranges = freeRanges
        .map(([a, b]) => (a === b ? short(a) : `${short(a)}–${short(b)}`))
        .join(", ");
      const kinds = Object.entries(net.by_kind || {})
        .map(([k, n]) => `${this._t(`kind_${k}`)} ${n}`)
        .join(" · ");
      html += `<tr class="group"><td colspan="5"><b>${esc(this._t("ipam_subnet", { subnet: net.subnet, used: net.used, free: net.free, online: net.online }))}</b>${
        net.conflicts ? ` <span class="bat-text error">⚠ ${esc(this._t("ipam_conflicts", { count: net.conflicts }))}</span>` : ""
      }<div class="sub">${esc(kinds)}</div>${
        ranges ? `<div class="sub">${esc(this._t("ipam_free"))}: <span class="mono">${esc(ranges)}</span>${freeRanges.length >= 40 ? ` ${esc(this._t("ipam_more"))}` : ""}</div>` : ""
      }</td></tr>`;
      html += addrs
        .map((a) => {
          const flag = a.conflict
            ? ` <span class="bat-text error" title="${esc(this._t("ipam_conflict_title"))}">⚠</span>`
            : a.shared
            ? ` <span class="badge" title="${esc(this._t("ipam_shared_title"))}">${esc(this._t("ipam_shared"))}</span>`
            : "";
          const status = a.online === true ? "online" : a.online === false ? "offline" : "unknown";
          return `<tr ${a.ci_id ? `data-ci="${esc(a.ci_id)}"` : ""} class="${a.ci_id && a.ci_id === this._selected ? "selected" : ""}">
            <td class="mono nowrap">${esc(a.ip)}${flag}</td>
            <td class="name">${esc(a.name)}${a.hostname && a.hostname !== a.name ? `<div class="sub">${esc(a.hostname)}</div>` : ""}</td>
            <td class="mono wide">${esc(a.mac || "")}</td>
            <td class="wide">${esc(this._t(`kind_${a.kind}`))}</td>
            <td class="nowrap"><span class="dot ${status}"></span>${esc(this._t(status))}</td>
          </tr>`;
        })
        .join("");
    }
    root.getElementById("count").textContent = this._t("count", { shown, total: this._cis.length });
    body.innerHTML = ipam.subnets?.length ? html : note("ipam_empty");
  }

  _certState(days) {
    if (days == null) return "";
    return days < 0 ? this._t("cert_expired") : this._t("cert_left", { days });
  }

  _certClass(days) {
    if (days == null) return "";
    return days < 0 ? "error" : days <= (this._certDays ?? 30) ? "warn" : "ok";
  }

  _lastSeenText(ci) {
    if (!ci.last_seen) return this._t("last_seen_unknown");
    const via = ci.last_seen_source ? ` · ${this._t(`last_seen_via_${ci.last_seen_source}`)}` : "";
    return `${this._absolute(ci.last_seen)} (${this._relative(ci.last_seen)})${via}`;
  }

  async _portScan(ciId) {
    if (!ciId || this._portScanning) return;
    this._portScanning = ciId;
    this._renderDetail();
    await this._action({ type: "homecmdb/port_scan", ci_id: ciId });
    this._portScanning = null;
    this._renderDetail();
  }

  _onPortScanClick({ dataset: { action, ci, value } }) {
    if (action === "ps-use") {
      this._action({ type: "homecmdb/set_overrides", ci_id: ci, values: { ci_class: value } });
    } else if (action === "ps-dismiss") {
      this._action({ type: "homecmdb/port_scan/dismiss", ci_id: ci });
    }
  }

  /** What the open ports point to, and why: always worded as an assumption. */
  _portScanGuess({ guess }) {
    const text = this._t(`ps_${guess.certainty}`, { kind: this._t(`ps_kind_${guess.kind}`) });
    return `<strong>${esc(text)}</strong> <span class="sub">(${esc(this._t("ps_because", { ports: guess.ports.join(", ") }))})</span>`;
  }

  _portScanButtons(ci) {
    if (!ci.port_scan.suggest) return "";
    const cls = ci.port_scan.guess.ci_class;
    return `<div class="buttons">
      <button class="action" data-action="ps-use" data-ci="${esc(ci.ci_id)}" data-value="${esc(cls)}">${esc(this._t("ps_use", { class: this._className(cls) }))}</button>
      <button class="action secondary" data-action="ps-dismiss" data-ci="${esc(ci.ci_id)}">${esc(this._t("ps_dismiss"))}</button></div>`;
  }

  _portScanSection(ci) {
    const scan = ci.port_scan;
    if (!scan?.at) return "";
    const ports = scan.open.map((o) => `${o.port} (${o.service})`).join(", ");
    const silent = { true: "ps_silent_online", false: "ps_silent_offline" }[scan.online] || "ps_silent";
    const reason = { answered: "ps_none", absent: "ps_absent" }[scan.state] || silent;
    const found = !scan.open.length
      ? `<p class="sub">${esc(this._t(reason))}</p>`
      : "";
    return `<h3>${esc(this._t("section_port_scan"))}</h3>${found}
      <dl>
        ${ports ? `<dt>${esc(this._t("ps_guess"))}</dt><dd>${scan.guess ? this._portScanGuess(scan) : esc(this._t("ps_no_guess"))}${this._portScanButtons(ci)}</dd>
        <dt>${esc(this._t("ps_open"))}</dt><dd>${esc(ports)}</dd>` : ""}
        <dt>${esc(this._t("ps_at"))}</dt><dd>${esc(this._absolute(scan.at))} · ${esc(scan.address)}</dd>
      </dl>`;
  }

  _renderPortScans() {
    const box = this.shadowRoot.getElementById("port-scans");
    if (!box) return;
    const items = this._cis.filter((ci) => ci.port_scan?.suggest && !ci.stale);
    box.hidden = !items.length;
    if (!items.length) return;
    const open = box.querySelector("details")?.open ? "open" : "";
    box.innerHTML = `<details ${open}>
      <summary>${esc(this._t("ps_suggestions", { count: items.length }))}</summary>
      <p class="sub">${esc(this._t("ps_suggestions_hint"))}</p>
      <ul class="suggestions">${items
        .map(
          (ci) => `<li>
            <div><button class="link" data-action="ci" data-value="${esc(ci.ci_id)}">${esc(ci.name)}</button> → ${this._portScanGuess(ci.port_scan)}</div>
            ${this._portScanButtons(ci)}
          </li>`,
        )
        .join("")}</ul>
    </details>`;
  }

  async _rediscover(ciId) {
    if (!ciId || this._rediscovering) return;
    this._rediscovering = ciId;
    this._rediscovered = null;
    this._renderDetail();
    const result = await this._action({ type: "homecmdb/rediscover", ci_id: ciId });
    this._rediscovering = null;
    this._rediscovered = result ? { ...result, ci_id: ciId } : null;
    this._renderDetail();
    if (result?.certificate) this._fetch();
  }

  _rediscoverText(r) {
    const parts = [];
    if (r.reachable === true) parts.push(this._t("rediscover_reachable", { address: r.address }));
    else if (r.reachable === false) parts.push(this._t("rediscover_no_answer", { addresses: r.addresses.join(", ") }));
    else parts.push(this._t("rediscover_no_address"));
    if (r.router_ok === false) parts.push(this._t("scan_router_failed"));
    if (r.connections) parts.push(this._t("rediscover_connections", { count: r.connections }));
    if (r.certificate) parts.push(this._t("rediscover_certificate"));
    return parts.join(" ");
  }

  _certText(ciId) {
    const c = this._certs?.certificates?.[ciId];
    if (!c) return null;
    if (c.managed === "cloud") return this._t("cert_cloud");
    if (!c.expires) return c.error || null;
    return `${this._day(c.expires.slice(0, 10))} (${this._certState(c.days_left)})${c.self_signed ? `, ${this._t("cert_self_signed")}` : c.private_ca ? `, ${this._t("cert_private_ca")}` : ""}`;
  }

  async _checkCerts() {
    try {
      await this._hass.callWS({ type: "homecmdb/certs/check" });
      this._certs = { ...(this._certs || {}), running: true };
      this._renderTable();
      clearTimeout(this._certTimer);
      this._certTimer = setTimeout(() => this._fetch(), 15000);
    } catch (err) {
      // Switched off in the meantime: the next refresh shows it.
    }
  }

  // Status of a service, by what you notice of it:
  //   down       something it cannot do without is down
  //   degraded   a part is down (one container of several, a disk), or it is hindered
  //   attention  it works, but there is something to do (an update, a full disk)
  //   ok         nothing going on
  _serviceState(ci) {
    if (!(ci.service_members || []).length) return { state: "unknown", trouble: [], stopped: [] };
    const ids = new Set([ci.ci_id, ...ci.service_members]); // nearest first
    const order = new Map([...ids].map((id, i) => [id, i]));
    const trouble = this._problems.filter(
      (p) => p.status === "open" && !notCounted(p) && p.ci_ids.some((id) => ids.has(id)),
    );
    const stopped = [...ids].filter((id) => isStopped(this._byId.get(id)));
    const needs = new Map([...ids].map((id) => [id, { hard: [], links: [], parts: [] }]));
    for (const r of this._relations) {
      if (!ids.has(r.from_ci) || !ids.has(r.to_ci)) continue;
      if (NEED_RELS.has(r.type)) needs.get(r.from_ci).hard.push(r.to_ci);
      else if (r.type === "connected_to") {
        // Only away from the service: networks can loop back.
        if (order.get(r.to_ci) > order.get(r.from_ci)) needs.get(r.from_ci).links.push(r.to_ci);
      }
      else if (PART_RELS.has(r.type)) needs.get(r.to_ci).parts.push(r.from_ci);
    }
    const direct = new Set([ci.ci_id, ...needs.get(ci.ci_id).hard]);

    const down = new Set(stopped);
    let limited = false;
    for (const p of trouble) {
      const hit = p.ci_ids.filter((id) => ids.has(id));
      const error = p.severity === "error";
      if (DOWN_RULES.has(p.rule)) hit.forEach((id) => down.add(id));
      // Without internet, only a service that is about the connection is down.
      else if (p.rule === "internet_down" && error && hit.some((id) => direct.has(id))) down.add(ci.ci_id);
      else if (LIMITED_RULES.has(p.rule)) limited = true;
      else if (error && DIRECT_LIMITED_RULES.has(p.rule) && hit.some((id) => direct.has(id))) limited = true;
    }
    limited ||= down.size > 0;
    // Pass "down" on to what needs it, until nothing changes. A second
    // network link or another running container keeps an item going.
    const allDown = (list) => list.length > 0 && list.every((id) => down.has(id));
    for (let changed = true; changed; ) {
      changed = false;
      for (const [id, need] of needs) {
        if (down.has(id)) continue;
        const running = need.parts.filter((part) => this._byId.get(part)?.run_state);
        if (need.hard.some((other) => down.has(other)) || allDown(need.links) || allDown(running)) {
          down.add(id);
          changed = true;
        }
      }
    }
    const state = down.has(ci.ci_id)
      ? "down"
      : limited
      ? "degraded"
      : trouble.some((p) => p.severity !== "info")
      ? "attention"
      : "ok";
    // What breaks the service first, then what only needs attention.
    const breaks = (p) => DOWN_RULES.has(p.rule) || LIMITED_RULES.has(p.rule);
    const sorted = sortProblems(trouble);
    return { state, trouble: [...sorted.filter(breaks), ...sorted.filter((p) => !breaks(p))], stopped };
  }

  _serviceStateText({ state, trouble }) {
    if (state !== "attention") return this._t(`svc_${state}`);
    const todo = trouble.filter((p) => p.severity !== "info");
    const updates = todo.every((p) => p.rule === "update_available");
    const key = updates ? (todo.length === 1 ? "update" : "updates") : todo.length === 1 ? "one" : "more";
    return this._t(`svc_attention_${key}`, { count: todo.length });
  }

  // Why a service has its status, the most important reasons first.
  _serviceReasons({ trouble, stopped }, max) {
    const name = (id) => this._byId.get(id)?.name || id;
    const lines = [
      ...stopped.map((id) => `${this._runText(this._byId.get(id))} · ${name(id)}`),
      ...trouble.map((p) => {
        const rule = TEXT.en[`rule_${p.rule}`] ? this._t(`rule_${p.rule}`) : p.rule;
        return `${rule} · ${p.ci_ids.map(name).join(", ")}`;
      }),
    ];
    return (
      lines.slice(0, max).map((line) => `<div class="sub">${esc(line)}</div>`).join("") +
      (lines.length > max ? `<div class="sub">+${lines.length - max}</div>` : "")
    );
  }

  // Business services: what the household uses and whether it works.
  _renderServices() {
    const root = this.shadowRoot;
    const body = root.getElementById("rows");
    root.getElementById("head").innerHTML = [
      ["col_name", ""],
      ["svc_col_status", ""],
      ["svc_col_members", "wide"],
      ["svc_col_trouble", "wide"],
    ]
      .map(([label, cls]) => `<th class="${cls}">${esc(this._t(label))}</th>`)
      .join("");
    const services = this._cis
      .filter((ci) => isService(ci))
      .sort((a, b) => a.name.localeCompare(b.name));
    root.getElementById("count").textContent = this._t("count", { shown: services.length, total: this._cis.length });
    if (!services.length) {
      body.innerHTML = `<tr><td class="empty" colspan="4">${esc(this._t("svc_empty"))}</td></tr>`;
      return;
    }
    body.innerHTML = services
      .map((ci) => {
        const status = this._serviceState(ci);
        return `<tr data-ci="${esc(ci.ci_id)}" class="${ci.ci_id === this._selected ? "selected" : ""}">
          <td class="name">${esc(ci.name)}${ci.notes ? `<div class="sub">${esc(ci.notes)}</div>` : ""}</td>
          <td class="nowrap"><span class="dot ${SERVICE_DOT[status.state]}"></span>${esc(this._serviceStateText(status))}</td>
          <td class="wide">${esc(this._t("svc_items", { count: (ci.service_members || []).length }))}</td>
          <td class="wide">${this._serviceReasons(status, 3)}</td>
        </tr>`;
      })
      .join("");
  }

  _servicesSection(ci) {
    const link = (id) => {
      const other = this._byId.get(id);
      return other
        ? `<li><button class="link" data-action="ci" data-value="${esc(id)}">${esc(other.name)}</button> <span class="sub">${esc(this._className(other.ci_class))}</span></li>`
        : "";
    };
    let html = "";
    if (isService(ci)) {
      const status = this._serviceState(ci);
      html += `<h3>${esc(this._t("section_service_members"))}</h3>
        <p><span class="dot ${SERVICE_DOT[status.state]}"></span>${esc(this._serviceStateText(status))}</p>
        ${this._serviceReasons(status, 5)}
        ${(ci.service_members || []).length ? `<ul class="relations">${ci.service_members.map(link).join("")}</ul>` : ""}`;
    }
    if ((ci.used_by_services || []).length) {
      html += `<h3>${esc(this._t("section_used_by"))}</h3><ul class="relations">${ci.used_by_services.map(link).join("")}</ul>`;
    }
    return html;
  }

  // Certificates of the CIs the filters show, soonest expiry first.
  _renderCerts(rows) {
    const root = this.shadowRoot;
    const body = root.getElementById("rows");
    root.getElementById("head").innerHTML = [
      ["col_name", ""],
      ["col_expires", ""],
      ["col_address", "wide"],
      ["col_issuer", "wide"],
    ]
      .map(([label, cls]) => `<th class="${cls}">${esc(this._t(label))}</th>`)
      .join("");
    const certs = this._certs;
    if (!certs?.enabled) {
      root.getElementById("count").textContent = "";
      body.innerHTML = `<tr><td class="empty" colspan="4">${esc(this._t("certs_off"))}</td></tr>`;
      return;
    }
    const all = certs.certificates || {};
    const items = rows
      .filter((ci) => all[ci.ci_id])
      .map((ci) => [ci, all[ci.ci_id]])
      .sort(([a, x], [b, y]) => (x.days_left ?? 1e9) - (y.days_left ?? 1e9) || a.name.localeCompare(b.name));
    root.getElementById("count").textContent = this._t("count", { shown: items.length, total: this._cis.length });
    const status = certs.running
      ? this._t("certs_running")
      : certs.last_run
      ? this._t("certs_last", { when: this._relative(certs.last_run), days: this._certDays ?? 30 })
      : this._t("certs_never");
    const head = `<tr><td class="sub" colspan="4">${esc(status)} ${
      certs.running ? "" : `<button class="link" data-action="certs-check">${esc(this._t("certs_check"))}</button>`
    }</td></tr>`;
    if (!items.length) {
      body.innerHTML = head + `<tr><td class="empty" colspan="4">${esc(this._t("certs_empty"))}</td></tr>`;
      return;
    }
    body.innerHTML = head + items
      .map(([ci, c]) => {
        const cls = this._certClass(c.days_left);
        const expires = c.managed === "cloud"
          ? `<span class="sub">${esc(this._t("cert_cloud"))}</span>`
          : c.expires
          ? `${esc(this._day(c.expires.slice(0, 10)))}<div class="sub bat-text ${cls}">${esc(this._certState(c.days_left))}</div>`
          : `<span class="sub">${esc(c.error || "")}</span>`;
        return `<tr data-ci="${esc(ci.ci_id)}" class="${ci.ci_id === this._selected ? "selected" : ""}">
          <td class="name">${esc(ci.name)}${c.subject ? `<div class="sub">${esc(c.subject)}</div>` : ""}</td>
          <td class="nowrap">${expires}</td>
          <td class="mono wide">${esc(`${c.host}:${c.port}`)}${c.expires && c.error ? `<div class="sub">${esc(c.error)}</div>` : ""}</td>
          <td class="wide">${esc(c.issuer || "")}${c.self_signed ? `<div class="sub">${esc(this._t("cert_self_signed"))}</div>` : c.private_ca ? `<div class="sub">${esc(this._t("cert_private_ca"))}</div>` : ""}</td>
        </tr>`;
      })
      .join("");
  }

  // --- Weekly report and back-ups -------------------------------------------

  async _loadReport() {
    this._reportLoading = true;
    const [report, backups] = await Promise.all([
      this._hass.callWS({ type: "homecmdb/report" }).catch(() => null),
      this._hass.callWS({ type: "homecmdb/backups" }).catch(() => null),
    ]);
    this._report = report || { enabled: false };
    this._backups = backups;
    this._reportLoading = false;
    if (this._filters.mode === "report") this._renderTable();
  }

  _names(items, key = "name") {
    if (!items?.length) return `<span class="sub">${esc(this._t("report_nothing"))}</span>`;
    const shown = items.slice(0, 20).map((it) => {
      const id = it.ci_id || it.ci_ids?.[0];
      const label = key === "names" ? (it.names || []).join(", ") || it.key : it.name;
      return id && this._byId?.has(id)
        ? `<button class="link" data-action="rep-ci" data-value="${esc(id)}">${esc(label)}</button>`
        : esc(label);
    });
    const more = items.length > 20 ? ` ${esc(this._t("report_more", { n: items.length - 20 }))}` : "";
    return shown.join(", ") + more;
  }

  _renderReport() {
    const root = this.shadowRoot;
    const body = root.getElementById("rows");
    root.getElementById("head").innerHTML = `<th style="width:30%"></th><th></th><th></th>`;
    root.getElementById("count").textContent = "";
    if (!this._report) {
      if (!this._reportLoading) this._loadReport();
      body.innerHTML = `<tr><td class="empty" colspan="3">…</td></tr>`;
      return;
    }
    const row = (label, value, extra = "") =>
      `<tr><td class="name">${esc(label)}</td><td colspan="2">${value}${extra}</td></tr>`;
    const rep = this._report;
    let html = "";
    // Back-ups first: a report can be long.
    const b = this._backups;
    if (b) {
      const auto = b.days > 0 ? this._t("backups_auto_days", { n: b.days }) : this._t("backups_auto_off");
      const busy = this._backupBusy;
      const actions = busy
        ? esc(this._t("backup_busy"))
        : `<div class="backup-actions"><button class="action" data-action="rep-backup">${esc(this._t("backup_make"))}</button><button class="action secondary" data-action="rep-import">${esc(this._t("backup_upload"))}</button><input id="backup-file" type="file" accept=".zip,application/zip" hidden></div>`;
      html += `<tr><td class="name"><b>${esc(this._t("backups_title"))}</b></td><td colspan="2">${actions}<div class="sub">${esc(
        this._t("backups_info", { docs: b.documents ? this._t("backups_docs") : "", auto, keep: b.keep }),
      )}</div>${b.last_error ? `<div class="sub bat-text error">${esc(this._t("backup_failed_last", { error: b.last_error }))}</div>` : ""}</td></tr>`;
      if (!b.backups?.length) html += `<tr><td class="empty" colspan="3">${esc(this._t("backups_none"))}</td></tr>`;
      for (const item of b.backups || []) {
        const date = this._absolute(item.created);
        html += `<tr><td class="nowrap">${esc(date)}<div class="sub">${esc(this._t(`reason_${item.reason}`))}</div></td>
          <td class="nowrap">${esc(Math.max(1, Math.round(item.size / 1024)))} kB</td>
          <td>${busy ? "" : ["download", "restore", "delete"]
            .map((a) => `<button class="link" data-action="rep-${a}" data-value="${esc(item.name)}" data-date="${esc(date)}">${esc(this._t(`backup_${a}`))}</button>`)
            .join(" · ")}</td></tr>`;
      }
    }
    if (!rep.enabled) {
      html += `<tr><td class="sub" colspan="3">${esc(this._t("report_off"))}</td></tr>`;
    } else {
      const make = this._reportBusy
        ? esc(this._t("report_making"))
        : `<button class="link" data-action="rep-make">${esc(this._t("report_make"))}</button>`;
      const r = rep.last;
      if (!r) {
        const day = this._t("weekdays").split(",")[rep.day] || "";
        html += `<tr><td class="sub" colspan="3">${esc(this._t("report_none", { day, hour: rep.hour }))} ${make}</td></tr>`;
      } else {
        const c = r.counts || {};
        html += `<tr><td class="sub" colspan="3">${esc(this._t("report_head", { date: this._absolute(r.created), when: this._relative(r.created) }))} ${make}</td></tr>`;
        if (r.changes_enabled === false) html += `<tr><td class="sub" colspan="3">${esc(this._t("report_changes_off"))}</td></tr>`;
        html += row(`${this._t("report_new")} (${c.new ?? 0})`, this._names(r.new));
        html += row(`${this._t("report_gone")} (${c.gone ?? 0})`, this._names(r.gone));
        html += row(this._t("report_changes"), esc(this._t("report_changes_text", { n: c.changes ?? 0, c: r.changed_cis ?? 0 })));
        const probs = (r.problems || [])
          .slice(0, 10)
          .map((p) => `<div class="sub">${esc(this._t(`rule_${p.rule}`))}: ${this._names([p], "names")}</div>`)
          .join("");
        html += row(
          this._t("report_problems"),
          esc(this._t("report_problems_text", { open: c.problems_open ?? 0, opened: c.problems_opened ?? 0, closed: c.problems_closed ?? 0 })),
          probs,
        );
        for (const sec of ["lifecycle", "batteries", "certificates", "vulnerabilities"]) {
          html += row(`${this._t(`report_${sec}`)} (${c[sec] ?? 0})`, this._names(r[sec], "names"));
        }
      }
    }
    body.innerHTML = html;
  }

  _onReportClick(ev) {
    const target = ev.target.closest("[data-action^=rep-]");
    if (!target) return false;
    const { action, value, date } = target.dataset;
    if (action === "rep-ci") this._select(value);
    else if (action === "rep-make") this._reportRun({ type: "homecmdb/report/create" }, "_reportBusy");
    else if (action === "rep-backup") this._reportRun({ type: "homecmdb/backup/create" }, "_backupBusy");
    else if (action === "rep-import") this.shadowRoot.getElementById("backup-file").click();
    else if (action === "rep-download") this._downloadBackup(value);
    else if (action === "rep-restore") this._restoreBackup(value, date);
    else if (action === "rep-delete") {
      if (window.confirm(this._t("backup_confirm_delete", { date }))) {
        this._reportRun({ type: "homecmdb/backup/delete", name: value }, "_backupBusy");
      }
    }
    return true;
  }

  async _reportRun(message, flag, done) {
    const notice = this.shadowRoot.getElementById("notice");
    this[flag] = true;
    this._renderTable();
    try {
      await this._hass.callWS(message);
      notice.textContent = done || "";
      notice.hidden = !done;
    } catch (err) {
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
    }
    this[flag] = false;
    await this._loadReport();
    if (message.type === "homecmdb/backup/restore") await this._fetch();
  }

  async _downloadBackup(name) {
    try {
      const { path } = await this._hass.callWS({
        type: "auth/sign_path",
        path: `/api/homecmdb/backup/${encodeURIComponent(name)}`,
        expires: 120,
      });
      const link = document.createElement("a");
      link.href = path;
      link.download = name;
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (err) {
      const notice = this.shadowRoot.getElementById("notice");
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
    }
  }

  /** Restore after a question; false when the user does not want it (yet). */
  _restoreBackup(name, date) {
    if (!window.confirm(this._t("backup_confirm_restore", { date }))) return false;
    this._reportRun({ type: "homecmdb/backup/restore", name }, "_backupBusy", this._t("backup_restored"));
    return true;
  }

  async _uploadBackup(file) {
    const notice = this.shadowRoot.getElementById("notice");
    let saved = null;
    this._backupBusy = true;
    this._renderTable();
    try {
      const resp = await this._hass.fetchWithAuth("/api/homecmdb/backup", {
        method: "POST",
        body: file,
        headers: { "Content-Type": "application/octet-stream" },
      });
      if (!resp.ok) {
        let message = resp.statusText;
        try {
          message = (await resp.json()).message || message;
        } catch (_e) {
          /* not json */
        }
        throw new Error(message);
      }
      saved = await resp.json();
      notice.hidden = true;
    } catch (err) {
      notice.textContent = this._t("action_failed", { error: errorText(err) });
      notice.hidden = false;
    }
    this._backupBusy = false;
    await this._loadReport();
    // Importing is meant to restore: ask right away.
    if (saved && !this._restoreBackup(saved.name, saved.created ? this._absolute(saved.created) : file.name)) {
      notice.textContent = this._t("backup_uploaded");
      notice.hidden = false;
    }
  }

  _cveSection(ci) {
    const cve = this._cve;
    if (!cve?.enabled || ci.ci_class === "service") return "";
    const item = cve.items?.[ci.ci_id];
    const head = `<h3>${esc(this._t("section_cve"))}</h3>`;
    // The NVD asks services that use its API to show this sentence in the application.
    const notice = `<p class="sub">${esc(this._t("cve_nvd_notice"))}</p>`;
    const status = cve.running
      ? `<p class="sub">${esc(this._t("cve_running"))}</p>`
      : `<p class="sub">${cve.last_run ? esc(this._t("cve_last", { when: this._relative(cve.last_run) })) : ""}
          <button class="link" data-action="cve-check">${esc(this._t("cve_check"))}</button>
          ${cve.last_error ? `<span class="error">${esc(this._t(`cve_err_${cve.last_error}`, {}) === `cve_err_${cve.last_error}` ? cve.last_error : this._t(`cve_err_${cve.last_error}`))}</span>` : ""}</p>`;
    const input = `<div class="merge">
        <input id="cve-cpe" placeholder="${esc(this._t("cve_placeholder"))}" value="${esc(item?.source === "manual" ? item.cpe : "")}">
        <button class="action" data-action="cve-set">${esc(this._t("cve_set"))}</button>
        ${item?.source === "manual" ? `<button class="action secondary" data-action="cve-clear">${esc(this._t("cve_clear"))}</button>` : ""}
      </div>`;
    const searched = item?.searched?.length
      ? `<p class="sub">${esc(this._t("cve_searched", { terms: item.searched.map((t) => `“${t}”`).join(", ") }))}</p>`
      : "";
    const why = item && !item.cpe && ["no_model", "pending", "not_found", "not_applicable"].includes(item.state)
      ? `<p class="sub">${esc(this._t(`cve_state_${item.state}`))}</p>`
      : "";
    const search = this._cveSearchBlock(ci, item);
    if (item?.state === "excluded")
      return `${head}<p class="sub">${esc(this._t("cve_state_excluded"))}</p><button class="action secondary" data-action="cve-clear">${esc(this._t("cve_clear"))}</button>${notice}`;
    const na = `<button class="link" data-action="cve-na">${esc(this._t("cve_not_applicable"))}</button>`;
    if (!item) return `${head}<p class="sub">${esc(this._t("cve_none"))}</p>${search}${input}${na}${status}${notice}`;
    const product = item.cpe
      ? `<dl><dt>${esc(this._t("cve_product"))}</dt><dd>${esc(item.cpe)} <span class="sub">(${esc(this._t(item.source === "manual" ? "cve_manual" : "cve_auto"))})</span></dd></dl>`
      : item.state === "not_applicable"
        ? why
        : `<p class="sub">${esc(this._t("cve_none"))}</p>${why}`;
    const pick = !item.cpe && item.candidates?.length
      ? `<p class="sub">${esc(this._t("cve_pick"))}</p><ul class="members">${item.candidates
          .map((c) => `<li><button class="link" data-action="cve-set" data-value="${esc(c.cpe)}">${esc(c.title)}</button> <span class="sub">${esc(c.cpe)}</span></li>`)
          .join("")}</ul>`
      : "";
    let list = "";
    if (item.cpe && cve.last_run) {
      const v = item.version;
      const items = item.cves
        .map((c) => {
          const tags = [
            c.kev ? `<span class="sev error">${esc(this._t("cve_kev"))}</span>` : "",
            c.cvss != null ? `<span class="badge">CVSS ${esc(c.cvss)}</span>` : "",
            c.epss != null ? `<span class="sub">${esc(this._t("cve_epss", { pct: (c.epss * 100).toFixed(1) }))}</span>` : "",
          ].join(" ");
          return `<li><div><a href="https://nvd.nist.gov/vuln/detail/${encodeURIComponent(c.id)}" target="_blank" rel="noreferrer">${esc(c.id)}</a> ${tags}</div><div class="sub">${esc(c.summary)}</div></li>`;
        })
        .join("");
      const note = v ? "" : `<p class="sub">${esc(this._t("cve_no_version"))}</p>`;
      list = item.count
        ? `${note}<p>${esc(v ? this._t("cve_found", { count: item.count, version: v }) : this._t("cve_found_all", { count: item.count }))}</p><ul class="members">${items}</ul>`
        : `${note}<p class="sub">${esc(v ? this._t("cve_clean", { version: v }) : this._t("cve_clean_all"))}</p>`;
    }
    return `${head}${product}${searched}${pick}${list}${search}${input}${item.source === "manual" ? "" : na}${status}${notice}`;
  }

  // Search the NVD product list by hand: words or a CPE pattern.
  _cveSearchBlock(ci, item) {
    const st = this._cveSearch?.ci_id === ci.ci_id ? this._cveSearch : null;
    const query = st?.query ?? item?.searched?.[0] ?? [ci.manufacturer, ci.model].filter(Boolean).join(" ");
    const results = st?.results
      ? st.results.length
        ? `<p class="sub">${esc(this._t("cve_search_found", { shown: st.results.length, total: st.total }))}</p><ul class="members">${st.results
            .map(
              (r) => `<li><button class="link" data-action="cve-set" data-value="${esc(r.cpe)}">${esc(r.title)}</button> <span class="sub mono">${esc(r.cpe)}</span>${
                r.cpe === item?.cpe ? ` <span class="badge">${esc(this._t("cve_current"))}</span>` : ""
              }</li>`,
            )
            .join("")}</ul>`
        : `<p class="sub">${esc(this._t("cve_search_none"))}</p>`
      : "";
    return `<details class="cve-search" ${st ? "open" : ""}>
      <summary>${esc(this._t("cve_search_title"))}</summary>
      <p class="sub">${esc(this._t("cve_search_help"))}</p>
      <div class="merge">
        <input id="cve-query" value="${esc(query)}" placeholder="${esc(this._t("cve_search_placeholder"))}">
        <button class="action" data-action="cve-search" ${st?.busy ? "disabled" : ""}>${esc(this._t(st?.busy ? "cve_search_busy" : "cve_search"))}</button>
      </div>
      ${st?.error ? `<div class="warn">${esc(st.error)}</div>` : ""}
      ${results}
    </details>`;
  }

  async _cveSearchRun(query) {
    const ciId = this._selected;
    query = query.trim();
    if (!ciId || !query) return;
    this._cveSearch = { ci_id: ciId, query, busy: true };
    this._renderDetail();
    try {
      const res = await this._hass.callWS({ type: "homecmdb/cve/search", query, ci_id: ciId });
      this._cveSearch = { ci_id: ciId, query, busy: false, results: res.results, total: res.total };
    } catch (err) {
      this._cveSearch = { ci_id: ciId, query, busy: false, error: err?.message || String(err) };
    }
    this._renderDetail();
  }

  _navigate(path) {
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  // Add a relation: the recommended types and items for this class, or all
  // of them with the recommended ones first.
  _relationForm(ci) {
    if (this._relForm?.ci !== ci.ci_id) this._relForm = { ci: ci.ci_id, type: null, target: "" };
    const form = this._relForm; // what was chosen, kept over live updates
    const advised = ADVISED_RELS[ci.ci_class] || {};
    const only = this._filters.relAdvised;
    const options = (list, isAdvised, option) => {
      const first = list.filter(isAdvised);
      const rest = list.filter((x) => !isAdvised(x));
      if (!first.length || !rest.length) return list.map(option).join("");
      if (only) return first.map(option).join("");
      return [["rel_advised", first], ["rel_others", rest]]
        .map(([label, group]) => `<optgroup label="${esc(this._t(label))}">${group.map(option).join("")}</optgroup>`)
        .join("");
    };

    const firstType = isService(ci) ? "depends_on" : Object.keys(advised)[0] || REL_TYPES[0];
    // A choice that the checkbox hides would be sent unseen: back to the default.
    if (!form.type || (only && Object.keys(advised).length && !advised[form.type])) form.type = firstType;
    const types = options(
      REL_TYPES,
      (t) => Boolean(advised[t]),
      (t) => `<option value="${t}"${t === form.type ? " selected" : ""}>${esc(this._t(`rel_${t}`))}</option>`,
    );
    const targets = options(
      this._cis
        .filter((o) => o.ci_id !== ci.ci_id && sourceOf(o) !== "removed")
        .sort((a, b) => (a.name || "").localeCompare(b.name || "")),
      (o) => (advised[form.type] || []).includes(o.ci_class),
      (o) =>
        `<option value="${esc(o.ci_id)}"${o.ci_id === form.target ? " selected" : ""}>${esc(`${o.name} (${this._className(o.ci_class)})`)}</option>`,
    );
    return `<div class="merge">
        <select id="rel-type">${types}</select>
        <select id="rel-target"><option value=""></option>${targets}</select>
        <button class="action" data-action="add-relation">${esc(this._t("add_relation"))}</button>
      </div>
      <p class="sub">${esc(this._t(`rel_help_${form.type}`))}</p>
      ${
        Object.keys(advised).length
          ? `<label class="sub"><input type="checkbox" id="rel-advised"${only ? " checked" : ""}> ${esc(this._t("rel_only_advised"))}</label>`
          : ""
      }`;
  }

  _onRelationChange(target) {
    const ci = this._byId.get(this._selected);
    if (!ci || !this._relForm) return;
    if (target.id === "rel-advised") {
      this._filters.relAdvised = target.checked;
      this._saveFilters();
    } else if (target.id === "rel-type") this._relForm.type = target.value;
    const root = this.shadowRoot;
    this._relForm.target = root.getElementById("rel-target").value;
    root.getElementById("rel-form").innerHTML = this._relationForm(ci);
    // An item that is no longer in the list is not chosen any more.
    this._relForm.target = root.getElementById("rel-target").value;
    root.getElementById(target.id)?.focus();
  }

  _renderDetail() {
    const root = this.shadowRoot;
    const panel = root.getElementById("detail");
    if (!panel) return;
    const ci = this._detailOpen && this._selected && this._byId.get(this._selected);
    root.getElementById("scrim").hidden = !ci;
    panel.hidden = !ci;
    if (!ci) return;

    const field = (key, value, sourceKey) => {
      if (value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length)) {
        return "";
      }
      const shown = Array.isArray(value) ? value.join(", ") : value;
      const manual = sourceKey && ci.sources[sourceKey] === "manual"
        ? ` <span class="badge manual">${esc(this._t("manual"))}</span>`
        : "";
      return `<dt>${esc(this._t(key))}</dt><dd>${esc(shown)}${manual}</dd>`;
    };
    const status = statusOf(ci);
    const ap = ci.access_point && this._byId.get(ci.access_point);
    const relations = this._relations
      .filter((r) => r.from_ci === ci.ci_id || r.to_ci === ci.ci_id)
      .map((r) => {
        const out = r.from_ci === ci.ci_id;
        const other = this._byId.get(out ? r.to_ci : r.from_ci);
        const type = this._t(`rel_${r.type}`);
        const label = this._t(out ? "rel_out" : "rel_in", { type: type.startsWith("rel_") ? r.type : type });
        const remove =
          r.source === "manual"
            ? ` <button class="icon small" data-action="remove-relation" data-value="${esc(JSON.stringify([r.from_ci, r.type, r.to_ci]))}" title="${esc(this._t("remove_relation"))}">✕</button>`
            : "";
        return `<li><span class="rel">${esc(label)}</span>
          <button class="link" data-action="ci" data-value="${esc(other?.ci_id || "")}">${esc(other?.name || (out ? r.to_ci : r.from_ci))}</button>${remove}</li>`;
      });
    const actions = [];
    if (ci.manual) {
      actions.push(
        `<button class="action secondary" data-action="remove-manual">${esc(this._t("remove_manual"))}</button>`,
      );
    }
    if (ci.removable) {
      actions.push(
        `<button class="action secondary" data-action="remove-gone">${esc(this._t("remove_gone"))}</button>`,
      );
    }
    if (!SOFTWARE_CLASSES.has(ci.ci_class) || ci.ip_addresses.length) {
      const busy = this._rediscovering === ci.ci_id;
      actions.push(
        `<button class="action secondary" data-action="rediscover" ${busy ? "disabled" : ""} title="${esc(this._t("rediscover_title"))}">${esc(this._t(busy ? "rediscovering" : "rediscover"))}</button>`,
      );
    }
    if (ci.port_scannable) {
      const busy = this._portScanning === ci.ci_id;
      actions.push(
        `<button class="action secondary" data-action="port-scan" ${this._portScanning ? "disabled" : ""} title="${esc(this._t("port_scan_title"))}">${esc(this._t(busy ? "port_scan_busy" : "port_scan"))}</button>`,
      );
    }
    if (ci.ha_device_id && ci.present_in_ha) {
      actions.push(
        `<button class="action" data-action="navigate" data-value="/config/devices/device/${esc(ci.ha_device_id)}">${esc(this._t("open_device"))}</button>`,
      );
    }
    if (ci.configuration_url && /^https?:\/\//.test(ci.configuration_url)) {
      actions.push(
        `<a class="action" href="${esc(ci.configuration_url)}" target="_blank" rel="noreferrer">${esc(this._t("open_config"))}</a>`,
      );
    }

    const members = (ci.members || []).map(
      (m) => `<li>
        <div><strong>${esc(m.name)}</strong> <span class="sub">${esc(m.integrations.join(", "))}</span></div>
        <div class="sub">${esc(
          [m.manufacturer, m.model, m.match.length ? this._matchText(m.match) : ""]
            .filter(Boolean)
            .join(" · "),
        )}</div>
        <div class="buttons">
          ${m.ha_device_id ? `<button class="link" data-action="navigate" data-value="/config/devices/device/${esc(m.ha_device_id)}">${esc(this._t("open_device"))}</button>` : ""}
          <button class="link" data-action="split" data-value="${esc(m.record_id)}">${esc(this._t("split"))}</button>
        </div>
      </li>`,
    );
    const mergeOptions = this._cis
      .filter(
        (o) =>
          o.ci_id !== ci.ci_id &&
          !SOFTWARE_CLASSES.has(o.ci_class) &&
          sourceOf(o) !== "removed" &&
          (ci.ha_device_id || o.ha_device_id),
      )
      .sort((a, b) => (a.name || "").localeCompare(b.name || ""))
      .map((o) => `<option value="${esc(o.ci_id)}">${esc(o.name)}${o.integrations.length ? ` (${esc(o.integrations.join(", "))})` : ""}</option>`)
      .join("");

    const ciProblems = this._problemsOf(ci.ci_id);
    const ciExceptions = this._exceptions.filter((e) => e.ci_id === ci.ci_id);
    const exceptionItems = ciExceptions.map((e) => {
      const rule = TEXT.en[`rule_${e.rule}`] ? this._t(`rule_${e.rule}`) : e.rule;
      const until = e.until ? ` · ${esc(this._t("until", { date: this._absolute(e.until) }))}` : "";
      const cond = this._conditionText({ days: e.days, from: e.from, to: e.to, entity_id: e.entity_id, state: e.state });
      return `<li><div><strong>${esc(rule)}</strong>${until}${cond ? ` · <span class="sub">${esc(cond)}</span>` : ""}${e.reason ? ` <span class="sub">— ${esc(e.reason)}</span>` : ""}</div>
        <div class="buttons"><button class="link" data-action="delete-exception" data-value="${esc(e.id)}">${esc(this._t("delete_exception"))}</button></div></li>`;
    });

    this._keepForm(panel, () => (panel.innerHTML = `
      <div class="detail-head">
        <div>
          <h2>${esc(ci.name)}</h2>
          <div class="sub">${esc(this._className(ci.ci_class))}${ci.class_reason ? ` <span class="badge" title="${esc(this._t("class_reason", { reason: this._t(`reason_${ci.class_reason}`) }))}">?</span>` : ""}${ci.stale ? ` <span class="badge" title="${esc(this._t("stale_title"))}">${esc(this._t("stale"))}</span>` : ""}${ci.transient ? ` <span class="badge" title="${esc(this._t("transient_title"))}">${esc(this._t("transient"))}</span>` : ""}${ci.previous_macs?.length ? ` <span class="badge" title="${esc(this._t("previous_macs_note", { count: ci.previous_macs.length }))}">${esc(this._t("rotating_mac"))}</span>` : ""}${ci.random_mac && !ci.previous_macs?.length ? ` <span class="badge" title="${esc(this._t("random_mac_title"))}">${esc(this._t("random_mac"))}</span>` : ""}${ci.upstream ? ` <span class="badge" title="${esc(this._t("upstream_title"))}">${esc(this._t("upstream"))}</span>` : ""} · <span class="dot ${status}"></span>${esc(this._statusText(ci))}${ci.last_seen ? ` · ${esc(this._relative(ci.last_seen))}` : ""}</div>
        </div>
        <button class="icon" data-action="close" title="${esc(this._t("close"))}">✕</button>
      </div>
      ${actions.length ? `<div class="actions">${actions.join("")}</div>` : ""}
      ${this._rediscovered?.ci_id === ci.ci_id ? `<div class="sub rediscover-result">${esc(this._rediscoverText(this._rediscovered))}</div>` : ""}
      ${this._portScanSection(ci)}
      ${this._notesSection(ci)}
      ${
        ciProblems.length
          ? `<h3>${esc(this._t("section_problems"))}</h3><ul class="problems">${ciProblems
              .map((p) => this._problemItem(p, p.ci_ids.length > 1))
              .join("")}</ul>`
          : ""
      }
      ${exceptionItems.length ? `<h3>${esc(this._t("section_exceptions"))}</h3><ul class="members">${exceptionItems.join("")}</ul>` : ""}
      <div class="history-row">${this._historyBlock(ci.ci_id)} · ${this._changesBlock(ci.ci_id)}</div>
      <h3>${esc(this._t("section_general"))}${this._editing === ci.ci_id ? "" : ` <button class="link" data-action="edit">${esc(this._t("edit"))}</button>`}</h3>
      ${this._editing === ci.ci_id ? this._editForm(ci) : ""}
      <dl ${this._editing === ci.ci_id ? "hidden" : ""}>
        ${ci.name_suggestion ? `<dt>${esc(this._t("name_better"))}</dt><dd>${esc(ci.name_suggestion)}${this._nameButtons(ci)}</dd>` : ""}
        ${ci.original_name ? `<dt>${esc(this._t("name_original"))}</dt><dd>${esc(ci.original_name)} <button class="link" data-action="set-name" data-ci="${esc(ci.ci_id)}" data-value="${esc(ci.original_name)}">${esc(this._t("name_restore"))}</button></dd>` : ""}
        ${field("f_manufacturer", ci.manufacturer, "manufacturer")}
        ${field("f_model", ci.model, "model")}
        ${field("f_firmware", ci.firmware, "firmware")}
        ${field("f_hardware_version", ci.hardware_version, "hardware_version")}
        ${field("bat_level", this._batteryText(ci.ci_id))}
        ${field("f_certificate", this._certText(ci.ci_id))}
        ${field("f_serial_number", ci.serial_number, "serial_number")}
        ${field("f_area", ci.area, "area")}
        ${field("f_floor", ci.floor)}
        ${field("f_labels", ci.labels)}
        ${ci.class_reason ? `<dt>${esc(this._t("class"))}</dt><dd>${esc(this._className(ci.ci_class))} <span class="sub">(${esc(this._t("class_reason", { reason: this._t(`reason_${ci.class_reason}`) }))})</span></dd>` : ""}
        ${field(isContainer(ci) ? "f_run_state_container" : "f_run_state_vm", this._runText(ci))}
        ${field("f_first_seen", this._absolute(ci.first_seen))}
        ${field("col_last_seen", this._lastSeenText(ci))}
        ${field("f_configuration_url", ci.configuration_url, "configuration_url")}
        ${field("f_ci_id", ci.ci_id)}
      </dl>
      <h3>${esc(this._t("section_network"))}</h3>
      <dl>
        ${field("f_ip", ci.ip_addresses)}
        ${field("f_former_ip", ci.former_ip_addresses)}
        ${field("f_hostname", ci.hostname)}
        ${field("f_transport", ci.transport ? this._t(`tr_${ci.transport}`) : null)}
        ${field("f_connection", ci.connection_type ? [this._t(`conn_${ci.connection_type}`), ci.wifi_band].filter(Boolean).join(" · ") : null)}
        ${field("f_wifi_network", ci.wifi_network ? (TEXT.en[`net_${ci.wifi_network}`] ? this._t(`net_${ci.wifi_network}`) : ci.wifi_network) : null)}
        ${ap ? `<dt>${esc(this._t("f_access_point"))}</dt><dd><button class="link" data-action="ci" data-value="${esc(ap.ci_id)}">${esc(ap.name)}</button></dd>` : ""}
        ${field("f_interfaces", ci.interfaces.map((i) => `${i.kind}: ${i.address}`))}
        ${field("f_previous_macs", (ci.previous_macs || []).slice().reverse())}
        ${field("f_switch_port", ci.switch_port)}
        ${this._meshFields(ci)}
        ${field(
          "f_ports",
          (ci.ports || []).map(
            (pt) =>
              `${pt.port}: ${!pt.enabled ? this._t("port_disabled") : pt.link_up ? pt.speed || "up" : this._t("port_down")}${
                pt.neighbors?.length ? ` · ${pt.neighbors.join(", ")}` : ""
              }`,
          ),
        )}
        ${field("f_connection_source", ci.connection)}
      </dl>
      ${this._servicesSection(ci)}
      ${this._energySection(ci, field)}
      ${this._containerSection(ci, field)}
      ${this._printerSection(ci, field)}
      ${this._storageSection(ci, field)}
      ${this._wanSection(ci, field)}
      ${this._lifeSection(ci)}
      ${this._cveSection(ci)}
      <h3>${esc(this._t("section_ha"))}</h3>
      <dl>
        ${field("f_present", this._t(ci.present_in_ha && ci.ha_device_id ? "yes" : "no"))}
        ${ci.disabled ? field("f_disabled", this._t("yes")) : ""}
        ${field("f_integrations", ci.integrations)}
        ${field("f_capabilities", ci.capabilities)}
      </dl>
      ${members.length ? `<h3>${esc(this._t("section_members"))}</h3><ul class="members">${members.join("")}</ul>` : ""}
      <h3>${esc(this._t("section_relations"))}</h3>
      ${relations.length ? `<ul class="relations">${relations.join("")}</ul>` : `<p class="sub">${esc(this._t("no_relations"))}</p>`}
      <div id="rel-form">${this._relationForm(ci)}</div>
      ${
        SOFTWARE_CLASSES.has(ci.ci_class) || sourceOf(ci) === "removed"
          ? ""
          : `<h3>${esc(this._t("merge_with"))}</h3>
        <div class="merge">
          <select id="merge-target"><option value=""></option>${mergeOptions}</select>
          <button class="action" data-action="merge-with">${esc(this._t("merge"))}</button>
        </div>`
      }
    `));
  }
}

const STYLE = `
  :host {
    display: block;
    height: 100%;
    background: var(--primary-background-color, #fafafa);
    color: var(--primary-text-color, #212121);
    font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
    --hc-border: var(--divider-color, rgba(0, 0, 0, 0.12));
  }
  .header {
    display: flex;
    align-items: center;
    gap: 8px;
    height: var(--header-height, 56px);
    padding: 0 12px;
    background: var(--app-header-background-color, var(--primary-color, #03a9f4));
    color: var(--app-header-text-color, #fff);
    border-bottom: var(--app-header-border-bottom, none);
    box-sizing: border-box;
  }
  .title { font-size: 20px; flex: 1; margin-left: 4px; }
  .count { font-size: 14px; opacity: 0.85; }
  .titles, .head-actions, .filters { display: contents; }
  #refresh { order: 1; }
  button.icon {
    background: none;
    border: none;
    color: inherit;
    font-size: 20px;
    width: 40px;
    height: 40px;
    border-radius: 50%;
    cursor: pointer;
  }
  button.icon:hover { background: rgba(127, 127, 127, 0.2); }
  button.icon.small { width: auto; height: auto; padding: 0 4px; font-size: 12px; }
  button.scan {
    background: none;
    border: 1px solid currentColor;
    color: inherit;
    border-radius: 16px;
    padding: 4px 12px;
    margin-left: 8px;
    cursor: pointer;
    font: inherit;
    font-size: 14px;
  }
  button.scan:disabled { opacity: 0.6; cursor: default; }
  .add-form .fields { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
  .add-form input, .add-form select { flex: 1 1 160px; min-width: 0; }
  .toolbar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 16px;
    align-items: center;
    padding: 12px 16px;
    background: var(--card-background-color, #fff);
    border-bottom: 1px solid var(--hc-border);
  }
  .toolbar label { display: flex; align-items: center; gap: 6px; font-size: 14px; color: var(--secondary-text-color, #727272); }
  .toolbar input[type="search"] { flex: 1 1 240px; min-width: 180px; }
  input[type="search"], select {
    font: inherit;
    font-size: 14px;
    padding: 6px 8px;
    border: 1px solid var(--hc-border);
    border-radius: 6px;
    background: var(--primary-background-color, #fafafa);
    color: var(--primary-text-color, #212121);
  }
  .check input { margin: 0; }
  .seg { display: inline-flex; max-width: 100%; box-sizing: border-box; border: 1px solid var(--hc-border); border-radius: 6px; overflow-x: auto; scrollbar-width: none; }
  .seg::-webkit-scrollbar { display: none; }
  .seg.more-left { mask-image: linear-gradient(to right, transparent, #000 40px); }
  .seg.more-right { mask-image: linear-gradient(to left, transparent, #000 40px); }
  .seg.more-left.more-right { mask-image: linear-gradient(to right, transparent, #000 40px calc(100% - 40px), transparent); }
  .seg button {
    flex: none; white-space: nowrap;
    font: inherit; font-size: 14px; padding: 6px 12px; border: none; cursor: pointer;
    background: var(--primary-background-color, #fafafa); color: var(--primary-text-color, #212121);
  }
  .seg button.on { background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); }
  .map-tools { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; padding: 8px 16px 0; font-size: 14px; }
  .map-tools label { display: flex; align-items: center; gap: 6px; color: var(--secondary-text-color, #727272); }
  .layers { display: inline-flex; flex-wrap: wrap; gap: 4px 12px; }
  .map-help { padding: 4px 16px 0; }
  .map-status { padding: 24px 16px; color: var(--secondary-text-color, #727272); }
  .map { position: relative; height: 480px; margin: 8px 16px 16px; border: 1px solid var(--hc-border); border-radius: 8px; background: var(--card-background-color, #fff); }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12px; color: var(--secondary-text-color, #727272); }
  .legend .lg { display: inline-flex; align-items: center; gap: 4px; }
  .legend i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; }
  .legend b { display: inline-block; width: 18px; height: 0; }
  .content { padding: 0; overflow: auto; }
  .map-more > summary { cursor: pointer; padding: 6px 16px 0; font-size: 14px; color: var(--secondary-text-color, #727272); }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  th {
    position: sticky;
    top: 0;
    text-align: left;
    font-weight: 500;
    color: var(--secondary-text-color, #727272);
    background: var(--primary-background-color, #fafafa);
    padding: 10px 12px;
    border-bottom: 1px solid var(--hc-border);
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
  }
  th.sorted { color: var(--primary-text-color, #212121); }
  td { padding: 8px 12px; border-bottom: 1px solid var(--hc-border); vertical-align: top; }
  tbody tr[data-ci] { cursor: pointer; }
  tbody tr[data-ci]:hover { background: rgba(127, 127, 127, 0.08); }
  tr.selected { background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.12) !important; }
  tr.muted td { opacity: 0.55; }
  td.name { font-weight: 500; }
  .sub { font-size: 12px; font-weight: normal; color: var(--secondary-text-color, #727272); }
  .nowrap { white-space: nowrap; }
  .mono { font-family: var(--code-font-family, monospace); font-size: 13px; }
  .empty { text-align: center; padding: 32px; color: var(--secondary-text-color, #727272); }
  .error { color: var(--error-color, #db4437); }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; vertical-align: middle; }
  .dot.online { background: var(--success-color, #43a047); }
  .dot.offline { background: var(--error-color, #db4437); }
  .bat-bar { display: inline-block; width: 64px; height: 8px; border-radius: 4px; background: rgba(127, 127, 127, 0.2); vertical-align: middle; overflow: hidden; }
  .bat-fill { display: block; height: 100%; background: var(--success-color, #43a047); }
  .bat-fill.warn { background: var(--warning-color, #ffa600); }
  .bat-fill.error { background: var(--error-color, #db4437); }
  .bat-text.warn { color: var(--warning-color, #ffa600); }
  .bat-text.error { color: var(--error-color, #db4437); }
  tr.group td { background: var(--secondary-background-color, #f5f5f5); cursor: default; }
  .pre { white-space: pre-wrap; }
  .file-pick { cursor: pointer; display: inline-flex; align-items: center; }
  .edit-form textarea { flex: 1; font: inherit; }
  .edit-form > textarea { width: 100%; box-sizing: border-box; }
  .dot.unknown { background: var(--disabled-text-color, #9e9e9e); }
  .dot.attention { background: var(--info-color, #039be5); }
  .dot.degraded { background: var(--warning-color, #ffa600); }
  .badge {
    display: inline-block;
    font-size: 11px;
    padding: 1px 6px;
    border-radius: 8px;
    border: 1px solid var(--hc-border);
    color: var(--secondary-text-color, #727272);
  }
  .badge.ha { border-color: var(--primary-color, #03a9f4); color: var(--primary-color, #03a9f4); }
  .badge.net { border-color: var(--success-color, #43a047); color: var(--success-color, #43a047); }
  .badge.manual { border-color: var(--warning-color, #ffa600); color: var(--warning-color, #ffa600); }
  .scrim { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.3); z-index: 10; }
  .detail {
    position: fixed;
    top: 0;
    right: 0;
    bottom: 0;
    width: min(440px, 100vw);
    overflow-y: auto;
    overflow-wrap: anywhere;
    background: var(--card-background-color, #fff);
    box-shadow: -2px 0 12px rgba(0, 0, 0, 0.25);
    padding: 16px 20px 32px;
    box-sizing: border-box;
    z-index: 11;
  }
  [hidden] { display: none !important; }
  .detail-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
  .detail h2 { margin: 4px 0; font-size: 20px; font-weight: 500; }
  .detail h3 {
    margin: 20px 0 6px;
    font-size: 13px;
    font-weight: 500;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--secondary-text-color, #727272);
  }
  dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 16px; margin: 0; font-size: 14px; }
  dt { color: var(--secondary-text-color, #727272); }
  dd { margin: 0; word-break: break-word; }
  .backup-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
  .action {
    font: inherit;
    font-size: 14px;
    padding: 6px 12px;
    border-radius: 6px;
    border: 1px solid var(--primary-color, #03a9f4);
    color: var(--primary-color, #03a9f4);
    background: none;
    cursor: pointer;
    text-decoration: none;
  }
  .notice { padding: 8px 16px; font-size: 14px; }
  .suggestion-box {
    padding: 8px 16px;
    background: var(--card-background-color, #fff);
    border-bottom: 1px solid var(--hc-border);
    font-size: 14px;
  }
  .suggestion-box summary { cursor: pointer; color: var(--warning-color, #ffa600); font-weight: 500; }
  .suggestions, .members { list-style: none; padding: 0; margin: 0; font-size: 14px; }
  .suggestions li, .members li { padding: 6px 0; border-bottom: 1px solid var(--hc-border); }
  .problem-box summary { color: var(--warning-color, #ffa600); }
  .problem-box summary.error { color: var(--error-color, #db4437); }
  .problems { list-style: none; padding: 0; margin: 0; font-size: 14px; }
  .problem-box .problems { max-height: 45vh; overflow-y: auto; }
  /* Problems, new devices and suggestions: one separator between each. */
  .problem-box > details + details { border-top: 1px solid var(--hc-border); margin-top: 8px; padding-top: 8px; }
  .problems li { padding: 6px 0; border-bottom: 1px solid var(--hc-border); }
  .problems li.muted { opacity: 0.7; }
  .sev {
    display: inline-block;
    font-size: 11px;
    text-transform: uppercase;
    padding: 0 6px;
    margin-right: 6px;
    border-radius: 8px;
    color: #fff;
    background: var(--info-color, #039be5);
  }
  .sev.warning { background: var(--warning-color, #ffa600); }
  .sev.error { background: var(--error-color, #db4437); }
  .prio {
    display: inline-block;
    font-size: 11px;
    padding: 0 6px;
    margin-right: 4px;
    border-radius: 8px;
    border: 1px solid var(--hc-border);
  }
  .prio.high { font-weight: 600; border-color: var(--error-color, #db4437); }
  .prio.low { opacity: 0.7; }
  .maintenance { margin-top: 8px; }
  .investigation textarea.brief { width: 100%; box-sizing: border-box; font: inherit; font-size: 12px; }
  .investigation { margin: 6px 0 6px 12px; padding: 6px 10px; border-left: 3px solid var(--hc-border); }
  .investigation ul { margin: 4px 0; padding-left: 18px; }
  .investigation li { border: none; padding: 2px 0; }
  .ai-answer { margin-top: 6px; }
  .maintenance-form label, .conditions label { display: inline-block; margin: 2px 8px 2px 0; }
  .warn { color: var(--warning-color, #ffa600); }
  .edit-form { display: flex; flex-direction: column; gap: 6px; margin: 4px 0 12px; }
  .edit-form label { display: grid; grid-template-columns: 140px 1fr auto; gap: 8px; align-items: center; }
  .edit-form input, .edit-form select { font: inherit; padding: 4px 6px; min-width: 0; }
  .edit-form label.check { display: flex; gap: 6px; margin-left: 148px; }
  .edit-form .icon-pick { display: flex; gap: 6px; align-items: center; min-width: 0; }
  .edit-form .icon-pick input[type="text"] { flex: 1; }
  .icon-preview { width: 28px; height: 28px; flex: none; display: inline-flex; align-items: center; justify-content: center; border-radius: 50%; background: var(--secondary-background-color, #eee); }
  .icon-preview img { width: 24px; height: 24px; object-fit: contain; }
  .icon-preview ha-icon { --mdc-icon-size: 20px; }
  .ignore-form { display: flex; flex-direction: column; gap: 6px; margin: 8px 0 4px; max-width: 420px; }
  .ignore-form input[type="text"], .ignore-form select { font: inherit; padding: 4px 6px; }
  .buttons { display: flex; gap: 12px; margin-top: 4px; }
  .action.secondary { border-color: var(--hc-border); color: var(--secondary-text-color, #727272); }
  .merge { display: flex; gap: 8px; }
  .merge select { flex: 1; min-width: 0; }
  .relations { list-style: none; padding: 0; margin: 0; font-size: 14px; }
  .relations li { padding: 3px 0; }
  .rel { color: var(--secondary-text-color, #727272); margin-right: 6px; }
  button.link, label.link {
    font: inherit;
    background: none;
    border: none;
    padding: 0;
    color: var(--primary-color, #03a9f4);
    cursor: pointer;
    text-align: left;
  }
  @media (max-width: 870px) {
    .wide { display: none; }
  }
  @media (min-width: 701px) {
    .phone-only { display: none; }
  }
  @media (min-width: 701px) and (max-width: 870px) {
    td.mono .wide { display: inline; }
  }
  /* Phone: actions in a menu, filters folded, everything within the width. */
  @media (max-width: 700px) {
    .header { position: relative; gap: 4px; padding: 0 4px; }
    .titles { display: flex; flex-direction: column; flex: 1; min-width: 0; margin-left: 4px; }
    .title { flex: none; margin: 0; font-size: 18px; line-height: 1.2; }
    .count { font-size: 12px; line-height: 1.3; }
    .title, .count { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    button.scan { flex: none; margin: 0; padding: 8px 12px; border-radius: 20px; white-space: nowrap; }
    .head-actions.open {
      display: flex;
      flex-direction: column;
      position: absolute;
      top: 100%;
      right: 8px;
      z-index: 9;
      min-width: 180px;
      padding: 4px 0;
      border: 1px solid var(--hc-border);
      border-radius: 8px;
      background: var(--card-background-color, #fff);
      color: var(--primary-text-color, #212121);
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
    }
    .head-actions:not(.open), .filters:not(.open) { display: none; }
    .head-actions button.scan, .head-actions button.icon {
      width: 100%;
      height: 44px;
      padding: 0 16px;
      border: none;
      border-radius: 0;
      font-size: 15px;
      text-align: left;
    }
    .toolbar { gap: 8px; padding: 8px 12px; }
    .seg { flex: 1 1 100%; }
    .seg button { padding: 10px 14px; }
    .toolbar input[type="search"] { flex: 1 1 0; min-width: 0; }
    input[type="search"], .filters select { font-size: 16px; min-height: 40px; box-sizing: border-box; }
    .filters.open { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 12px; flex: 1 1 100%; }
    .filters.open label { min-width: 0; }
    .filters.open label:not(.check) { flex-direction: column; align-items: stretch; gap: 2px; }
    .filters.open label.check { min-height: 36px; order: 1; }
    .filters.open select { width: 100%; min-width: 0; }
    .map-tools { gap: 8px; padding: 8px 12px 0; }
    .map { margin: 8px 12px 12px; }
    /* The name gets the room that the address and status leave. */
    #rows td { overflow-wrap: anywhere; }
    #rows td, #head th { padding-left: 8px; padding-right: 8px; }
    #rows td:first-child, #head th:first-child { padding-left: 12px; }
    #rows td.mono, #rows td.nowrap { width: 1%; }
    #rows td:not(.name) .badge { white-space: nowrap; }
    #rows td.mono { overflow-wrap: normal; white-space: normal; font-size: 12px; }
    .detail { padding: 0 16px calc(32px + var(--safe-area-inset-bottom, 0px)); }
    .detail-head {
      position: sticky;
      top: 0;
      z-index: 1;
      padding: calc(12px + var(--safe-area-inset-top, 0px)) 0 8px;
      background: var(--card-background-color, #fff);
    }
    .detail-head button.icon { flex: none; }
    .edit-form label { grid-template-columns: 124px 1fr auto; }
    .edit-form .icon-pick { flex-wrap: wrap; }
    .edit-form .icon-pick input[type="text"] { flex: 1 1 100px; }
    .edit-form label.check { margin-left: 0; }
    .merge { flex-wrap: wrap; }
    .merge select, .merge input { flex: 1 1 140px; min-width: 0; }
  }
`;

if (!customElements.get("homecmdb-panel")) {
  customElements.define("homecmdb-panel", HomeCMDBPanel);
}
