/**
 * HomeCMDB dashboard card: open problems and available updates at a glance.
 *
 * Reads the "Open problems" sensor of HomeCMDB (no extra connection), so it
 * also works for users that are not administrators. Tapping opens the
 * HomeCMDB panel (administrators only).
 *
 *   type: custom:homecmdb-card
 *   entity: sensor.homecmdb_open_problems   # optional, found by itself
 *   title: Netwerk                          # optional
 *   show: all | problems | updates          # optional, default all
 *   max_items: 8                            # optional
 */

const TEXT = {
  en: {
    title: "Home network",
    no_sensor: "HomeCMDB sensor not found. Is HomeCMDB set up?",
    all_good: "No open problems",
    updates: "Updates",
    problems: "Problems",
    more: "{n} more",
    error: "critical",
    warning: "warnings",
    info: "info",
    rule_offline: "Offline",
    rule_new_device: "New device",
    rule_ip_conflict: "IP conflict",
    rule_ip_reused: "IP address handed out again",
    rule_update_available: "Update",
    rule_battery_low: "Battery low",
    rule_supply_low: "Printer supply low",
    rule_storage_problem: "Storage problem",
    rule_internet_down: "Internet connection down",
    rule_warranty_expiring: "Warranty ends soon",
    rule_end_of_life: "End of life",
    rule_router_privileges: "Router key has too many rights",
    rule_vulnerability: "Vulnerabilities",
    open_panel: "Open HomeCMDB",
  },
  nl: {
    title: "Thuisnetwerk",
    no_sensor: "HomeCMDB-sensor niet gevonden. Is HomeCMDB ingesteld?",
    all_good: "Geen open problemen",
    updates: "Updates",
    problems: "Problemen",
    more: "nog {n}",
    error: "kritiek",
    warning: "waarschuwingen",
    info: "info",
    rule_offline: "Offline",
    rule_new_device: "Nieuw apparaat",
    rule_ip_conflict: "IP-conflict",
    rule_ip_reused: "IP-adres opnieuw uitgedeeld",
    rule_update_available: "Update",
    rule_battery_low: "Batterij bijna leeg",
    rule_supply_low: "Toner of inkt bijna op",
    rule_storage_problem: "Opslagprobleem",
    rule_internet_down: "Internetverbinding weg",
    rule_warranty_expiring: "Garantie verloopt binnenkort",
    rule_end_of_life: "Einde levensduur",
    rule_router_privileges: "Routersleutel heeft te veel rechten",
    rule_vulnerability: "Kwetsbaarheden",
    open_panel: "HomeCMDB openen",
  },
};

const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

class HomeCMDBCard extends HTMLElement {
  setConfig(config) {
    this._config = { show: "all", max_items: 8, ...(config || {}) };
    this._sig = null;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    const state = this._state();
    const sig = state ? `${state.state}|${state.last_updated}|${hass.language}` : "none";
    if (sig !== this._sig) {
      this._sig = sig;
      this._render();
    }
  }

  getCardSize() {
    return 3;
  }

  static getStubConfig() {
    return {};
  }

  _t(key, vars = {}) {
    const lang = (this._hass?.locale?.language || this._hass?.language || "en").split("-")[0];
    const text = (TEXT[lang] || TEXT.en)[key] ?? TEXT.en[key] ?? key;
    return text.replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");
  }

  _state() {
    const hass = this._hass;
    if (!hass) return null;
    if (this._config?.entity) return hass.states[this._config.entity] || null;
    // Find the sensor by its platform, so a renamed entity still works.
    for (const [id, entry] of Object.entries(hass.entities || {})) {
      if (entry.platform === "homecmdb" && hass.states[id]?.attributes?.problems) {
        return hass.states[id];
      }
    }
    return Object.values(hass.states).find(
      (s) => s.entity_id.startsWith("sensor.") && Array.isArray(s.attributes?.problems)
        && s.attributes.by_severity !== undefined,
    ) || null;
  }

  _render() {
    if (!this._config) return;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const state = this._state();
    const title = this._config.title ?? this._t("title");
    let body;
    if (!this._hass) {
      body = "";
    } else if (!state) {
      body = `<div class="empty">${esc(this._t("no_sensor"))}</div>`;
    } else {
      body = this._body(state.attributes);
    }
    this.shadowRoot.innerHTML = `
      <style>
        ha-card { padding: 16px; cursor: pointer; }
        .head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
        .title { font-size: 1.2em; font-weight: 500; }
        .chips { display: flex; gap: 6px; flex-wrap: wrap; }
        .chip { border-radius: 12px; padding: 2px 8px; font-size: 0.85em; color: #fff; }
        .chip.error { background: var(--error-color, #db4437); }
        .chip.warning { background: var(--warning-color, #ffa600); }
        .chip.info { background: var(--info-color, #039be5); }
        .ok { color: var(--success-color, #43a047); margin-top: 8px; }
        h4 { margin: 12px 0 4px; font-size: 0.9em; color: var(--secondary-text-color); font-weight: 500; }
        ul { list-style: none; margin: 0; padding: 0; }
        li { display: flex; gap: 8px; align-items: baseline; padding: 3px 0; }
        .dot { width: 8px; height: 8px; border-radius: 50%; flex: none; align-self: center; }
        .dot.error { background: var(--error-color, #db4437); }
        .dot.warning { background: var(--warning-color, #ffa600); }
        .dot.info { background: var(--info-color, #039be5); }
        .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .what { color: var(--secondary-text-color); font-size: 0.85em; white-space: nowrap; }
        .more, .empty { color: var(--secondary-text-color); font-size: 0.85em; margin-top: 4px; }
      </style>
      <ha-card>
        <div class="head"><div class="title">${esc(title)}</div>${state ? this._chips(state.attributes) : ""}</div>
        ${body}
      </ha-card>`;
    this.shadowRoot.querySelector("ha-card").onclick = () => this._open();
  }

  _chips(attrs) {
    const sev = attrs.by_severity || {};
    return `<div class="chips">${["error", "warning", "info"]
      .filter((s) => sev[s])
      .map((s) => `<span class="chip ${s}">${sev[s]} ${esc(this._t(s))}</span>`)
      .join("")}</div>`;
  }

  _body(attrs) {
    const all = attrs.problems || [];
    if (!all.length) return `<div class="ok">✓ ${esc(this._t("all_good"))}</div>`;
    const show = this._config.show;
    const max = Number(this._config.max_items) || 8;
    const updates = all.filter((p) => p.rule === "update_available");
    const problems = all.filter((p) => p.rule !== "update_available");
    const section = (label, items, render, total) => {
      if (!items.length) return "";
      const shown = items.slice(0, max);
      const rest = total - shown.length;
      return `<h4>${esc(label)}</h4><ul>${shown.map(render).join("")}</ul>${
        rest > 0 ? `<div class="more">${esc(this._t("more", { n: rest }))}</div>` : ""
      }`;
    };
    const byRule = attrs.by_rule || {};
    const problemTotal = Object.entries(byRule)
      .filter(([r]) => r !== "update_available")
      .reduce((a, [, n]) => a + n, 0);
    let html = "";
    if (show !== "updates") {
      html += section(
        this._t("problems"),
        problems,
        (p) => `<li><span class="dot ${esc(p.severity)}"></span><span class="name">${esc(
          p.names.join(", ") || "?",
        )}</span><span class="what">${esc(this._what(p))}</span></li>`,
        problemTotal,
      );
    }
    if (show !== "problems") {
      html += section(
        this._t("updates"),
        updates,
        (p) => `<li><span class="dot ${esc(p.severity)}"></span><span class="name">${esc(
          p.title || p.names.join(", "),
        )}</span><span class="what">${esc(
          [p.installed_version, p.latest_version].filter(Boolean).join(" → "),
        )}</span></li>`,
        byRule.update_available || 0,
      );
    }
    return html || `<div class="ok">✓ ${esc(this._t("all_good"))}</div>`;
  }

  _what(problem) {
    let text = this._t(`rule_${problem.rule}`);
    if (["ip_conflict", "ip_reused"].includes(problem.rule) && problem.ip) text += ` ${problem.ip}`;
    if (problem.rule === "vulnerability" && problem.count) text += ` (${problem.count})`;
    return text;
  }

  _open() {
    if (!this._hass?.user?.is_admin) return;
    history.pushState(null, "", "/homecmdb");
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }
}

if (!customElements.get("homecmdb-card")) {
  customElements.define("homecmdb-card", HomeCMDBCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "homecmdb-card",
    name: "HomeCMDB",
    description: "Open problems and updates of your home network.",
    preview: true,
  });
}
