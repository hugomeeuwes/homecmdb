// Map icons: which icon a CI gets, and the image Cytoscape draws for it.
// Order: the CI's own icon (set by hand), the icon chosen for its class, a
// guess from the device itself (name, model, maker, integration), the class
// icon. Icons are "mdi:<name>", a /local/ file or a small uploaded PNG.
// The default Material Design icons are bundled (vendor/mdi-icons.js); any
// other mdi name is taken from Home Assistant's own icon set via <ha-icon>.

import { MDI_PATHS } from "./vendor/mdi-icons.js";

export const CLASS_ICONS = {
  network_device: "mdi:lan",
  hardware: "mdi:desktop-tower",
  hypervisor: "mdi:server-network",
  virtual_machine: "mdi:monitor",
  container: "mdi:docker",
  iot_device: "mdi:home-automation",
  media_device: "mdi:play-box-outline",
  energy_device: "mdi:flash",
  vehicle: "mdi:car",
  client: "mdi:devices",
  file_system: "mdi:harddisk",
  operating_system: "mdi:console",
  application: "mdi:application",
  service: "mdi:cog",
  business_service: "mdi:briefcase-outline",
  unknown: "mdi:help-circle-outline",
};

// [classes (null = any), words in name/model/maker/integration, icon].
// First match wins, so the more specific words come first. Generic words,
// never names of one particular home.
const RULES = [
  [null, ["printer", "laserjet", "officejet", "deskjet", "pixma", "ecotank"], "mdi:printer"],
  [["network_device"], ["firewall"], "mdi:wall-fire"],
  [["network_device"], ["opnsense", "pfsense", "router", "gateway", "fritz", "openwrt", "mikrotik", "edgerouter", "modem"], "mdi:router-network"],
  [["network_device"], ["deco", "access point", "accesspoint", "eap", "unifi ap", "u6", "mesh", "wifi", "repeater", "extender"], "mdi:access-point"],
  [["network_device"], ["switch", "tl-sg", "gs1", "gs3", "usw", "sg1", "sg2"], "mdi:switch"],
  [["hardware", "iot_device"], ["zbt", "zigbee stick", "dongle", "conbee", "sonoff zigbee", "skyconnect", "coordinator"], "mdi:usb-flash-drive"],
  [["hardware"], ["raspberry", "rpi", "home assistant green", "home assistant yellow"], "mdi:raspberry-pi"],
  [["hardware"], ["disk", "ssd", "nvme", "hdd", "sata"], "mdi:harddisk"],
  [["hardware", "hypervisor"], ["nas", "synology", "qnap", "truenas", "unraid", "openmediavault", "omv"], "mdi:nas"],
  [["hardware", "hypervisor"], ["server", "prodesk", "nuc", "proxmox", "esxi"], "mdi:server"],
  [["operating_system", "application", "service"], ["home assistant", "hassio", "supervisor"], "mdi:home-assistant"],
  [["container", "application"], ["docker", "portainer", "container"], "mdi:docker"],
  [null, ["smoke", "protect", "rookmelder", "co alarm"], "mdi:smoke-detector-variant"],
  [null, ["doorbell", "deurbel"], "mdi:doorbell-video"],
  [null, ["camera", "cam ", "cctv", "reolink", "eufy", "arlo"], "mdi:cctv"],
  [null, ["thermostat", "climate", "tado", "nest learning", "radiator", "trv"], "mdi:thermostat"],
  [null, ["vacuum", "roborock", "roomba", "robot", "stofzuiger"], "mdi:robot-vacuum"],
  [null, ["washing", "wasmachine", "dryer", "droger", "dishwasher", "vaatwasser"], "mdi:washing-machine"],
  [null, ["air purifier", "luchtreiniger", "purifier"], "mdi:air-purifier"],
  [null, ["fan", "ventilator"], "mdi:fan"],
  [null, ["pump", "pomp"], "mdi:water-pump"],
  [["energy_device"], ["meter", "p1", "dsmr", "homewizard"], "mdi:meter-electric"],
  [["energy_device"], ["solar", "inverter", "omvormer", "enphase", "solaredge", "growatt"], "mdi:solar-power"],
  [["energy_device"], ["charger", "wallbox", "laadpaal", "easee", "zaptec", " ev"], "mdi:ev-station"],
  [["energy_device"], ["battery", "batterij", "powerwall"], "mdi:home-battery"],
  [["media_device", "client"], ["tv", "television", "bravia", "shield", "chromecast", "apple tv", "fire tv", "kodi", "webos", "tizen"], "mdi:television"],
  [["media_device", "iot_device"], ["speaker", "sonos", "nest mini", "home mini", "nest audio", "echo", "homepod", "soundbar"], "mdi:speaker"],
  [["media_device", "client"], ["playstation", "xbox", "nintendo", "console"], "mdi:gamepad-variant"],
  [["media_device"], ["receiver", "avr", "denon", "marantz", "yamaha"], "mdi:audio-video"],
  [null, ["lock", "slot"], "mdi:lock"],
  [null, ["blind", "cover", "curtain", "gordijn", "rolluik", "shutter"], "mdi:blinds"],
  [null, ["remote", "button", "knop", "dimmer switch"], "mdi:remote"],
  [null, ["door", "window", "deur", "raam", "contact"], "mdi:door"],
  [null, ["motion", "presence", "occupancy", "beweging", "pir"], "mdi:motion-sensor"],
  [null, ["temperature", "temp", "humidity", "climate sensor", "weather"], "mdi:thermometer"],
  [null, ["bridge", "hub"], "mdi:hub"],
  [null, ["plug", "socket", "stekker", "outlet", "stopcontact"], "mdi:power-socket-eu"],
  [null, ["light", "lamp", "bulb", "hue", "led", "spot", "lux"], "mdi:lightbulb"],
  [["client"], ["watch", "garmin", "fitbit"], "mdi:watch"],
  [["client"], ["ipad", "tablet", "galaxy tab"], "mdi:tablet"],
  [["client"], ["iphone", "phone", "pixel", "galaxy", "android", "oneplus", "telefoon"], "mdi:cellphone"],
  [["client"], ["laptop", "macbook", "notebook", "thinkpad", "chromebook"], "mdi:laptop"],
  [["client"], ["desktop", "imac", "pc", "workstation"], "mdi:desktop-tower-monitor"],
  [["iot_device"], ["zigbee", "zha", "z2m", "zigbee2mqtt"], "mdi:zigbee"],
  [["iot_device"], ["zwave", "z-wave", "zwave_js"], "mdi:z-wave"],
  [["iot_device"], ["bluetooth", "ble"], "mdi:bluetooth"],
];

const VEHICLE_RULES = [
  [["ebike", "e-bike", "bike", "bicycle", "fiets", "bakfiets"], "mdi:bicycle-electric"],
  [["scooter", "step"], "mdi:scooter"],
  [["motorcycle", "motorbike", "motorfiets"], "mdi:motorbike"],
];

// What the device says about itself first; its integration only if that
// tells nothing (a "Hue motion sensor" is a sensor, not a lamp).
const ownText = (ci) => ` ${[ci.name, ci.original_name, ci.model, ci.manufacturer].filter(Boolean).join(" ").toLowerCase()} `;
const sourceText = (ci) => ` ${[...(ci.integrations || []), ci.transport].filter(Boolean).join(" ").toLowerCase()} `;

const escape = (w) => w.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// A key starts a word ("lock" not in "clock"); short keys ("tv", "pc",
// "led") must be the whole word.
const matchers = new Map();
const hasWord = (text, word) => {
  if (!matchers.has(word)) {
    const end = word.trim().length <= 3 ? "([^a-z0-9]|$)" : "";
    matchers.set(word, new RegExp(`(^|[^a-z0-9])${escape(word)}${end}`));
  }
  return matchers.get(word).test(text);
};

const firstRule = (ci, text) => {
  for (const [classes, keys, icon] of RULES) {
    if (classes && !classes.includes(ci.ci_class)) continue;
    if (keys.some((k) => hasWord(text, k))) return icon;
  }
  return null;
};

export function guessIcon(ci) {
  if (["battery", "battery_gateway"].includes(ci.energy_role)) return "mdi:home-battery";
  // Only its own rules: a car called "Light" is still a car.
  if (ci.ci_class === "vehicle") {
    const text = ownText(ci) + sourceText(ci);
    return VEHICLE_RULES.find(([keys]) => keys.some((k) => hasWord(text, k)))?.[1] || CLASS_ICONS.vehicle;
  }
  const found = firstRule(ci, ownText(ci)) || firstRule(ci, sourceText(ci));
  if (found) return found;
  if (ci.mesh_role === "coordinator") return "mdi:usb-flash-drive";
  if (ci.transport === "zigbee" && ci.ci_class === "iot_device") return "mdi:zigbee";
  return CLASS_ICONS[ci.ci_class] || CLASS_ICONS.unknown;
}

// The icon a CI shows on the map, with where it comes from.
export function iconFor(ci, classIcons = {}) {
  if (ci.icon) return { icon: ci.icon, from: "ci" };
  if (classIcons[ci.ci_class]) return { icon: classIcons[ci.ci_class], from: "class" };
  return { icon: guessIcon(ci), from: "auto" };
}

export const isImage = (icon) => /^(data:image\/png;base64,|\/)/.test(icon || "");
export const validIcon = (icon) => /^mdi:[a-z0-9]+(-[a-z0-9]+)*$/.test(icon) || isImage(icon);

// mdi name -> SVG path; bundled ones right away, others from <ha-icon>.
const paths = new Map(Object.entries(MDI_PATHS).map(([k, v]) => [`mdi:${k}`, v]));
const pending = new Map();

function haIconPath(name) {
  if (pending.has(name)) return pending.get(name);
  const job = (async () => {
    if (!customElements.get("ha-icon")) return null;
    const el = document.createElement("ha-icon");
    el.icon = name;
    el.style.cssText = "position:fixed;left:-100px;top:-100px;width:24px;height:24px;visibility:hidden";
    document.body.appendChild(el);
    try {
      for (let i = 0; i < 40; i += 1) {
        await new Promise((r) => setTimeout(r, 50));
        const svg = el.shadowRoot?.querySelector("ha-svg-icon");
        const d = svg?.path || svg?.shadowRoot?.querySelector("path")?.getAttribute("d");
        if (d) return d;
      }
      return null;
    } finally {
      el.remove();
    }
  })();
  pending.set(name, job);
  return job;
}

// Look up the paths of all mdi icons that are not bundled (once each).
export async function prepareIcons(icons) {
  const todo = [...new Set(icons)].filter((i) => i && i.startsWith("mdi:") && !paths.has(i));
  await Promise.all(
    todo.map(async (name) => {
      const d = await haIconPath(name);
      paths.set(name, d || null);
    }),
  );
}

const urls = new Map();

// Image for Cytoscape: a white mdi icon as SVG data URL, or the file itself.
// null if an mdi name is unknown (the CI then falls back to its class icon).
export function iconUrl(icon, color = "#ffffff") {
  if (!icon) return null;
  if (isImage(icon)) return icon;
  const d = paths.get(icon);
  if (!d) return null;
  const key = `${icon}|${color}`;
  if (!urls.has(key)) {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="${color}" d="${d}"/></svg>`;
    urls.set(key, `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`);
  }
  return urls.get(key);
}

// The image to draw for a CI (with fallbacks if an mdi name is unknown).
export function ciIconUrl(ci, classIcons = {}) {
  const { icon } = iconFor(ci, classIcons);
  return (
    iconUrl(icon) ||
    iconUrl(classIcons[ci.ci_class]) ||
    iconUrl(guessIcon(ci)) ||
    iconUrl(CLASS_ICONS[ci.ci_class] || CLASS_ICONS.unknown)
  );
}

// An uploaded picture as a 64x64 PNG data URL (small enough to store).
export function shrinkImage(file, size = 64) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = size;
      canvas.height = size;
      const ctx = canvas.getContext("2d");
      const scale = Math.min(size / img.width, size / img.height);
      const w = img.width * scale;
      const h = img.height * scale;
      ctx.drawImage(img, (size - w) / 2, (size - h) / 2, w, h);
      URL.revokeObjectURL(url);
      resolve(canvas.toDataURL("image/png"));
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("not an image"));
    };
    img.src = url;
  });
}
