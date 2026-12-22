// Network map for the HomeCMDB panel, drawn with Cytoscape.js.
// Cytoscape is bundled in ./vendor (no CDN) and loaded only when the map is
// opened, so the list view stays as light as before. The layout runs in the
// browser; Home Assistant only serves the inventory it already has.

const CYTOSCAPE_URL = new URL(
  `./vendor/cytoscape.esm.min.js${new URL(import.meta.url).search}`,
  import.meta.url,
).href;
let cytoscapeModule = null;

// Relations that place a CI "under" another one (child -> parent).
const TREE_TYPES = new Set(["connected_to", "runs_on", "part_of", "passthrough_to"]);

const CLASS_STYLE = {
  network_device: { color: "#1e88e5", shape: "round-rectangle", size: 26 },
  hardware: { color: "#546e7a", shape: "rectangle", size: 24 },
  hypervisor: { color: "#6d4c41", shape: "hexagon", size: 26 },
  virtual_machine: { color: "#8d6e63", shape: "round-rectangle", size: 22 },
  container: { color: "#a1887f", shape: "barrel", size: 20 },
  iot_device: { color: "#43a047", shape: "ellipse", size: 16 },
  media_device: { color: "#8e24aa", shape: "diamond", size: 20 },
  energy_device: { color: "#f9a825", shape: "star", size: 20 },
  client: { color: "#00897b", shape: "ellipse", size: 18 },
  file_system: { color: "#78909c", shape: "barrel", size: 14 },
  operating_system: { color: "#757575", shape: "tag", size: 18 },
  application: { color: "#757575", shape: "tag", size: 16 },
  service: { color: "#9e9e9e", shape: "tag", size: 14 },
  business_service: { color: "#e53935", shape: "star", size: 22 },
  unknown: { color: "#bdbdbd", shape: "ellipse", size: 16 },
};

// Relation layers that can be switched off on the map.
export const LAYERS = ["network", "devices", "hosting", "depends"];
export const layerOf = (r) => {
  if (r.type === "depends_on") return "depends";
  if (r.type === "reads") return "devices";
  if (r.type !== "connected_to") return "hosting";
  return ["router", "wifi", "zigbee_mesh"].includes(r.source) ? "network" : "devices";
};

// Column order when items are grouped per transport.
export const GROUP_ORDER = ["wifi", "thread", "ethernet", "zigbee", "zwave", "bluetooth", "other"];

export const LEGEND_CLASSES = Object.keys(CLASS_STYLE);
export const classColor = (cls) => (CLASS_STYLE[cls] || CLASS_STYLE.unknown).color;

// Force-directed: hubs (router, mesh nodes, coordinator, host) end up in the
// middle of their own cluster. Tree layouts get far too wide with ~100 leaves.
const layoutOptions = (randomize) => ({
  name: "cose",
  animate: false,
  randomize,
  nodeRepulsion: () => 6000,
  idealEdgeLength: () => 50,
  nodeOverlap: 8,
  numIter: 400,
  padding: 20,
});

export class NetworkMap {
  // onSelect(id, open): select an item (open = also show its details);
  // onFocus(id): show only that item's branch; describe(id) -> {title, sub}
  // for the info card; extraItems(id) -> [{label, run}] for the menu;
  // t(key, vars) translates.
  constructor(container, { onSelect, onFocus, describe, extraItems, t }) {
    this._container = container;
    this._onSelect = onSelect;
    this._onFocus = onFocus || (() => {});
    this._describe = describe || (() => null);
    this._extraItems = extraItems || (() => []);
    this._t = (key, vars) => escapeHtml(t ? t(key, vars) : key);
    this._cy = null;
    this._structure = "";
    this._viewKey = null;
    this._pins = {};
    this._hidden = new Set(this._load("hidden", []));
    this._highlighted = null;
    this.dragBranch = true;
  }

  // Build the graph from the CIs the list would show, plus the devices on the
  // way up (router, mesh node, host) so every device keeps its context.
  // layers: relation layers to draw (see layerOf); focus: only this CI with
  // everything above and below it.
  // groupBy(ci) -> key or null: put the items in columns side by side (e.g.
  // per transport); items without a key join the column of most of their
  // children. groupLabel(key) names a column.
  static graph(visible, byId, allRelations, severityOf, { isolated, layers, focus, groupBy, groupLabel, iconOf }) {
    const relations = allRelations.filter((r) => layers.has(layerOf(r)));
    const children = new Map();
    // What an item needs: its parents, and (with that layer on) what it
    // depends on, so a service brings its whole chain onto the map.
    const needs = new Map();
    const need = (from, to) => {
      if (!needs.has(from)) needs.set(from, []);
      needs.get(from).push(to);
    };
    for (const r of relations) {
      if (r.type === "depends_on") need(r.from_ci, r.to_ci);
      if (!TREE_TYPES.has(r.type)) continue;
      need(r.from_ci, r.to_ci);
      if (!children.has(r.to_ci)) children.set(r.to_ci, []);
      children.get(r.to_ci).push(r.from_ci);
    }
    const walk = (start, next, into) => {
      const stack = [...start];
      while (stack.length) {
        for (const id of next.get(stack.pop()) || []) {
          if (!into.has(id) && byId.has(id)) {
            into.add(id);
            stack.push(id);
          }
        }
      }
    };
    let shown = new Set(visible.map((ci) => ci.ci_id));
    if (focus && byId.has(focus)) {
      shown = new Set([focus]);
      walk([focus], children, shown);
    }
    const nodes = new Set(shown);
    walk(shown, needs, nodes);
    const edges = [];
    const linked = new Set();
    for (const r of relations) {
      if (!nodes.has(r.from_ci) || !nodes.has(r.to_ci) || r.from_ci === r.to_ci) continue;
      // Draw from parent to child (the router is the root).
      edges.push({
        group: "edges",
        data: { id: `${r.from_ci}|${r.type}|${r.to_ci}`, source: r.to_ci, target: r.from_ci },
        // Zigbee mesh: weak links (low LQI) stand out.
        classes: `t-${r.type} s-${r.source}${
          r.source === "zigbee_mesh" && (byId.get(r.from_ci)?.mesh_lqi ?? 255) < 80 ? " weak" : ""
        }`,
      });
      linked.add(r.from_ci);
      linked.add(r.to_ci);
    }
    const groups = groupBy ? NetworkMap._groups(nodes, byId, children, groupBy) : null;
    const elements = [];
    for (const id of nodes) {
      if (!isolated && !linked.has(id) && id !== focus) continue;
      const ci = byId.get(id);
      const style = CLASS_STYLE[ci.ci_class] || CLASS_STYLE.unknown;
      const status = ci.online === true ? "online" : ci.online === false ? "offline" : "unknown";
      const severity = severityOf(id);
      const label = ci.name.length > 28 ? `${ci.name.slice(0, 26)}…` : ci.name;
      const group = groups?.get(id);
      // Icon in the node: a bit larger, so it is recognisable.
      const icon = iconOf ? iconOf(ci) : null;
      const picture = Boolean(icon) && !icon.startsWith("data:image/svg");
      elements.push({
        group: "nodes",
        data: {
          id,
          label,
          color: picture ? "#ffffff" : style.color,
          shape: style.shape,
          size: icon ? Math.max(style.size + 8, 24) : style.size,
          icon: icon || undefined,
          group,
          parent: group ? `group:${group}` : undefined,
        },
        classes: [
          `st-${status}`,
          severity ? `sev-${severity}` : "",
          shown.has(id) ? "" : "context",
          picture ? "picture" : "",
        ]
          .filter(Boolean)
          .join(" "),
      });
    }
    // Groups (transport, subnet, VLAN) are boxes around their members.
    const boxes = [];
    if (groups) {
      for (const key of new Set(elements.map((e) => e.data.group))) {
        boxes.push({
          group: "nodes",
          data: { id: `group:${key}`, label: groupLabel ? groupLabel(key) : key, group: key, title: true },
          classes: "group-title",
          selectable: false,
          grabbable: false,
        });
      }
    }
    return [...boxes, ...elements, ...edges];
  }

  static _groups(nodes, byId, children, groupBy) {
    const groups = new Map();
    for (const id of nodes) {
      const key = groupBy(byId.get(id));
      if (key) groups.set(id, key);
    }
    // Hubs (router, border router, host) follow most of their children;
    // repeat so a chain of hubs is filled from the bottom up.
    for (let round = 0; round < 6; round++) {
      let changed = false;
      for (const id of nodes) {
        if (groups.has(id)) continue;
        const counts = new Map();
        for (const child of children.get(id) || []) {
          const key = groups.get(child);
          if (key) counts.set(key, (counts.get(key) || 0) + 1);
        }
        if (!counts.size) continue;
        groups.set(id, [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0][0]);
        changed = true;
      }
      if (!changed) break;
    }
    for (const id of nodes) if (!groups.has(id)) groups.set(id, "other");
    return groups;
  }

  async render(elements, { selected, textColor, accent, viewKey = "" }) {
    if (!cytoscapeModule) cytoscapeModule = (await import(CYTOSCAPE_URL)).default;
    const first = !this._cy;
    if (first) this._create(textColor, accent);
    const cy = this._cy;
    if (viewKey !== this._viewKey) {
      this._viewKey = viewKey;
      this._pins = this._load(`pins:${viewKey}`, {});
    }
    cy.resize(); // the container may just have become visible
    const structure = elements.map((e) => `${e.data.id}@${e.data.group || ""}`).sort().join(",");
    const changed = structure !== this._structure;
    cy.batch(() => {
      if (changed) {
        const wanted = new Set(elements.map((e) => e.data.id));
        const gone = cy.elements().filter((el) => !wanted.has(el.id()));
        // Removing a group box would remove what is in it as well.
        gone.nodes().children().filter((n) => wanted.has(n.id())).move({ parent: null });
        gone.remove();
      }
      for (const el of elements) {
        const existing = cy.getElementById(el.data.id);
        if (existing.nonempty()) {
          const { parent, ...data } = el.data;
          existing.data(data);
          // Keep what the user switched on (highlight, hidden, selection).
          const keep = KEEP_CLASSES.filter((c) => existing.hasClass(c));
          existing.classes([el.classes || "", ...keep].join(" "));
          if (existing.isNode() && (parent || null) !== (existing.parent().nonempty() ? existing.parent().id() : null)) {
            existing.move({ parent: parent ?? null });
          }
        } else {
          cy.add(el);
        }
      }
      cy.nodes().forEach((n) => {
        n.toggleClass("hidden", this._hidden.has(n.id()));
      });
    });
    if (changed) {
      this._structure = structure;
      if (first || this._needsLayout) {
        this._needsLayout = false;
        this.relayout(true);
      } else {
        // Live updates must not move the map under the user's cursor: new
        // items are placed next to their parent and nothing else moves.
        // "Rearrange" lays out everything again.
        cy.nodes(":childless").forEach((node) => {
          if (node.position("x") !== 0 || node.position("y") !== 0) return;
          const pin = this._pins[node.id()];
          if (pin) {
            node.position(pin);
            return;
          }
          const parent = node.incomers("node").first();
          const angle = Math.random() * 2 * Math.PI;
          if (parent.nonempty()) {
            node.position({
              x: parent.position("x") + 40 * Math.cos(angle),
              y: parent.position("y") + 40 * Math.sin(angle),
            });
          }
        });
      }
    }
    this._updateHiddenChip();
    this.select(selected);
    this._scheduleScrollbars();
  }

  select(id) {
    if (!this._cy) return;
    const cy = this._cy;
    const current = cy.$("node:selected");
    if (current.length === 1 && current.id() === id) {
      this._showInfo(id);
      return;
    }
    cy.batch(() => {
      current.unselect();
      cy.edges(".linked").removeClass("linked");
      if (id) {
        const node = cy.getElementById(id);
        node.select();
        node.connectedEdges().addClass("linked");
      }
    });
    this._showInfo(id);
  }

  // The next structural change (e.g. another filter) gets a full layout.
  invalidate() {
    this._needsLayout = true;
  }

  // "Rearrange": forget where items were dragged and lay out again.
  rearrange() {
    this._pins = {};
    this._save(`pins:${this._viewKey}`, this._pins);
    this.relayout(true);
  }

  relayout(randomize = true) {
    if (!this._cy) return;
    const cy = this._cy;
    const titles = cy.nodes("[?title]");
    const visible = cy.nodes(":childless").not(".hidden");
    if (titles.empty()) {
      visible.union(visible.edgesWith(visible)).layout(layoutOptions(randomize)).run();
    } else {
      // One box per group, side by side, each laid out on its own.
      // Known connection types in their usual order, subnets and VLANs in
      // natural order (192.168.2.x before 192.168.10.x), "other" last.
      const order = (key) => {
        if (key === "other") return GROUP_ORDER.length + 1;
        const i = GROUP_ORDER.indexOf(key);
        return i < 0 ? GROUP_ORDER.length : i;
      };
      const keys = titles
        .map((n) => n.data("group"))
        .sort((a, b) => order(a) - order(b) || a.localeCompare(b, undefined, { numeric: true }));
      let x = 0;
      for (const key of keys) {
        const box = cy.getElementById(`group:${key}`);
        const members = box.children();
        if (members.not(".hidden").empty()) continue;
        const width = Math.max(220, Math.sqrt(members.not(".hidden").length) * 110);
        // The layout needs the box together with everything in it.
        const inner = members.edgesWith(members);
        const part = box.union(members).union(inner);
        const bounds = { boundingBox: { x1: x, y1: 0, w: width, h: width }, fit: false };
        // Items that only link to other boxes (e.g. wifi clients of an access
        // point in another subnet) would end up in one line: use a grid.
        if (inner.length * 2 < members.length) {
          const cols = Math.ceil(Math.sqrt(members.length));
          bounds.boundingBox.h = Math.max(120, Math.ceil(members.length / cols) * 60);
          part.layout({ name: "grid", ...bounds, avoidOverlap: true, sort: (a, b) => a.data("label").localeCompare(b.data("label")) }).run();
        } else {
          part.layout({ ...layoutOptions(randomize), ...bounds }).run();
        }
        x += width + 140;
      }
    }
    // Items the user placed by hand stay where they were put.
    cy.batch(() => {
      for (const [id, pos] of Object.entries(this._pins)) {
        const node = cy.getElementById(id);
        if (node.nonempty()) node.position(pos);
      }
    });
    this.fit();
  }

  fit(eles) {
    if (!this._cy) return;
    const target = eles || this._cy.elements().not(".hidden");
    this._cy.fit(target.nonempty() ? target : undefined, 30);
  }

  center(id) {
    const node = this._cy?.getElementById(id);
    if (!node || node.empty()) return;
    this._cy.animate({ center: { eles: node }, zoom: Math.max(this._cy.zoom(), 1.2) }, { duration: 250 });
  }

  zoomBy(factor) {
    const cy = this._cy;
    if (!cy) return;
    const level = Math.min(cy.maxZoom(), Math.max(cy.minZoom(), cy.zoom() * factor));
    cy.zoom({ level, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } });
  }

  // Everything this item hangs on or depends on (up to the router or host)
  // and everything that hangs on it, the rest fades out until the highlight is cleared.
  highlight(id) {
    const cy = this._cy;
    const node = cy?.getElementById(id);
    if (!node || node.empty()) return;
    const tree = (dir) => {
      const seen = node.collection();
      let front = node;
      while (front.nonempty()) {
        // Up includes what it depends on (a service's chain); down does not.
        const next = dir === "up" ? front.incomers("edge") : front.outgoers("edge").not(".t-depends_on");
        const ends = (dir === "up" ? next.sources() : next.targets()).difference(seen);
        seen.merge(next).merge(ends);
        front = ends;
      }
      return seen;
    };
    const keep = node.closedNeighborhood().union(tree("up")).union(tree("down"));
    const withBoxes = keep.union(keep.parents());
    cy.batch(() => {
      cy.elements().removeClass("faded");
      cy.elements().difference(withBoxes).addClass("faded");
    });
    this._highlighted = id;
    this._updateHiddenChip();
    this.fit(keep);
  }

  clearHighlight() {
    this._cy?.elements().removeClass("faded");
    this._highlighted = null;
    this._updateHiddenChip();
  }

  hide(id, branch = false) {
    const node = this._cy?.getElementById(id);
    if (!node || node.empty()) return;
    const nodes = branch ? this._branch(node) : node;
    nodes.forEach((n) => this._hidden.add(n.id()));
    nodes.addClass("hidden");
    if (nodes.some((n) => n.selected())) this._onSelect(null, false);
    this._save("hidden", [...this._hidden]);
    this._updateHiddenChip();
  }

  showHidden() {
    this._hidden.clear();
    this._save("hidden", []);
    this._cy?.nodes(".hidden").removeClass("hidden");
    this._updateHiddenChip();
  }

  get hiddenCount() {
    return this._cy ? this._cy.nodes(".hidden").length : 0;
  }

  resize() {
    this._cy?.resize();
    this._scheduleScrollbars();
  }

  destroy() {
    this._resizeObserver?.disconnect();
    if (this._outside) window.removeEventListener("pointerdown", this._outside, true);
    this._cy?.destroy();
    this._cy = null;
    this._structure = "";
    this._container.replaceChildren();
  }

  // Everything below a node (its branch), not following "depends on".
  _branch(node) {
    const seen = node.collection().merge(node);
    let front = node;
    while (front.nonempty()) {
      const next = front.outgoers("edge").not(".t-depends_on").targets().difference(seen);
      seen.merge(next);
      front = next;
    }
    return seen;
  }

  _load(key, fallback) {
    try {
      return JSON.parse(localStorage.getItem(`homecmdb-map-${key}`)) ?? fallback;
    } catch {
      return fallback;
    }
  }

  _save(key, value) {
    try {
      localStorage.setItem(`homecmdb-map-${key}`, JSON.stringify(value));
    } catch {
      // Private mode or full storage: the map still works, it just forgets.
    }
  }

  _create(textColor, accent) {
    const host = this._container;
    host.replaceChildren();
    host.insertAdjacentHTML(
      "beforeend",
      `<style>${OVERLAY_CSS}</style>
      <div class="hcm-cy"></div>
      <div class="hcm-bar hcm-h"><div class="hcm-thumb"></div></div>
      <div class="hcm-bar hcm-v"><div class="hcm-thumb"></div></div>
      <div class="hcm-zoom">
        <button data-zoom="in" title="${this._t("map_zoom_in")}">+</button>
        <button data-zoom="out" title="${this._t("map_zoom_out")}">−</button>
        <button data-zoom="fit" title="${this._t("map_fit")}">⤢</button>
      </div>
      <div class="hcm-chips"></div>
      <div class="hcm-info" hidden></div>
      <div class="hcm-menu" hidden></div>`,
    );
    const $ = (sel) => host.querySelector(sel);
    this._els = {
      cy: $(".hcm-cy"),
      h: $(".hcm-h"),
      v: $(".hcm-v"),
      chips: $(".hcm-chips"),
      info: $(".hcm-info"),
      menu: $(".hcm-menu"),
    };
    this._cy = cytoscapeModule({
      container: this._els.cy,
      minZoom: 0.05,
      maxZoom: 4,
      boxSelectionEnabled: false,
      selectionType: "single",
      // Sharp enough, and far cheaper on high-DPI tablets and phones.
      pixelRatio: 1,
      style: [
        {
          selector: "node[size]",
          style: {
            "background-color": "data(color)",
            shape: "data(shape)",
            width: "data(size)",
            height: "data(size)",
          },
        },
        {
          selector: "node[icon]",
          style: {
            "background-image": "data(icon)",
            "background-fit": "none",
            "background-width": "64%",
            "background-height": "64%",
            "background-clip": "none",
          },
        },
        // An own picture fills the node, on white.
        {
          selector: "node.picture",
          style: { "background-width": "86%", "background-height": "86%", "border-width": 1, "border-color": "#bdbdbd" },
        },
        {
          selector: "node",
          style: {
            label: "data(label)",
            color: textColor,
            "font-size": 9,
            "min-zoomed-font-size": 7,
            "text-valign": "bottom",
            "text-margin-y": 3,
            // A click on the name counts as a click on the item.
            "text-events": "yes",
            "border-width": 0,
          },
        },
        { selector: "node.st-online", style: { "border-width": 2, "border-color": "#2e7d32" } },
        {
          selector: "node.st-offline",
          style: { "border-width": 2, "border-color": "#9e9e9e", "border-style": "dashed", "background-opacity": 0.45 },
        },
        { selector: "node.sev-info", style: { "border-width": 3, "border-color": "#1e88e5" } },
        { selector: "node.sev-warning", style: { "border-width": 4, "border-color": "#fb8c00" } },
        { selector: "node.sev-error", style: { "border-width": 4, "border-color": "#e53935" } },
        { selector: "node.context", style: { opacity: 0.4 } },
        {
          selector: "node.group-title",
          style: {
            "background-color": accent,
            "background-opacity": 0.05,
            "border-width": 1,
            "border-color": accent,
            "border-opacity": 0.5,
            shape: "round-rectangle",
            padding: 24,
            "font-size": 16,
            "font-weight": "bold",
            "text-valign": "top",
            "text-halign": "center",
            "text-margin-y": -4,
            "min-zoomed-font-size": 0,
            "text-events": "no",
            events: "no",
          },
        },
        {
          selector: "node:selected",
          style: { "overlay-color": accent, "overlay-opacity": 0.3, "overlay-padding": 8, "font-weight": "bold" },
        },
        { selector: "node:active", style: { "overlay-color": accent, "overlay-opacity": 0.2, "overlay-padding": 8 } },
        {
          selector: "edge",
          style: { width: 1.2, "line-color": "#9e9e9e", "curve-style": "straight", opacity: 0.8 },
        },
        { selector: "edge.s-wifi", style: { "line-style": "dashed", "line-color": "#42a5f5" } },
        { selector: "edge.s-zigbee_mesh", style: { "line-style": "dashed", "line-color": "#43a047" } },
        { selector: "edge.s-zigbee_mesh.weak", style: { "line-color": "#e53935", width: 2 } },
        { selector: "edge.t-runs_on", style: { "line-color": "#8d6e63", width: 2 } },
        { selector: "edge.t-passthrough_to", style: { "line-style": "dashed", "line-color": "#8e24aa" } },
        {
          selector: "edge.t-reads",
          style: {
            "line-style": "dotted",
            "line-color": "#f9a825",
            "target-arrow-shape": "triangle",
            "target-arrow-color": "#f9a825",
          },
        },
        {
          selector: "edge.t-depends_on",
          style: {
            "line-style": "dotted",
            "line-color": "#fb8c00",
            "source-arrow-shape": "triangle",
            "source-arrow-color": "#fb8c00",
          },
        },
        { selector: "edge.linked", style: { width: 3, "line-color": accent, opacity: 1, "z-index": 10 } },
        { selector: ".faded", style: { opacity: 0.12 } },
        { selector: ".hidden", style: { display: "none" } },
      ],
    });
    const cy = this._cy;

    // Cytoscape remembers where its canvas is on the page and only notices
    // scrolling inside the same document. In Home Assistant the map sits in
    // a shadow root and boxes above it (problems, suggestions) change
    // height, so clicks could land next to the item that was clicked. Measure
    // again right before every interaction.
    const fresh = () => cy.renderer()?.invalidateContainerClientCoordsCache?.();
    for (const type of ["pointerdown", "mousedown", "touchstart", "wheel", "contextmenu"]) {
      this._els.cy.addEventListener(type, fresh, { capture: true, passive: true });
    }
    if (typeof ResizeObserver !== "undefined") {
      this._resizeObserver = new ResizeObserver(() => {
        fresh();
        cy.resize();
        this._scheduleScrollbars();
      });
      this._resizeObserver.observe(host);
    }

    cy.on("tap", "node", (ev) => {
      this._closeMenu();
      if (ev.target.data("title")) return;
      this._onSelect(ev.target.id(), false);
    });
    cy.on("dbltap", "node", (ev) => {
      if (!ev.target.data("title")) this._onSelect(ev.target.id(), true);
    });
    cy.on("tap", (ev) => {
      if (ev.target !== cy) return;
      this._closeMenu();
      if (this._highlighted) this.clearHighlight();
      else this._onSelect(null, false);
    });
    cy.on("cxttap", (ev) => {
      const node = ev.target !== cy && ev.target.isNode?.() && !ev.target.data("title") ? ev.target : null;
      this._openMenu(node, ev.renderedPosition);
    });
    // Long press on a touch screen opens the same menu (not with a mouse:
    // holding the button before dragging is normal there).
    cy.on("taphold", "node", (ev) => {
      if (!ev.originalEvent?.type?.startsWith("touch") || ev.target.data("title")) return;
      this._openMenu(ev.target, ev.renderedPosition);
    });

    // Dragging an item takes everything below it along (when switched on),
    // and the spot is remembered for this view.
    cy.on("grab", "node", (ev) => {
      const node = ev.target;
      this._dragging = { node, start: { ...node.position() }, last: { ...node.position() }, branch: this.dragBranch ? this._branch(node).not(node) : null };
    });
    cy.on("drag", "node", (ev) => {
      const d = this._dragging;
      if (!d || d.node !== ev.target) return;
      const pos = ev.target.position();
      const dx = pos.x - d.last.x;
      const dy = pos.y - d.last.y;
      d.last = { ...pos };
      if (d.branch?.nonempty()) d.branch.shift({ x: dx, y: dy });
      this._scheduleScrollbars();
    });
    cy.on("free", "node", (ev) => {
      const d = this._dragging;
      this._dragging = null;
      if (!d || d.node !== ev.target) return;
      // A plain click also grabs and frees: only a real move is remembered.
      const pos = ev.target.position();
      if (Math.abs(pos.x - d.start.x) < 1 && Math.abs(pos.y - d.start.y) < 1) return;
      const moved = d.branch ? d.branch.union(d.node) : d.node;
      moved.forEach((n) => {
        if (!n.data("title")) this._pins[n.id()] = { ...n.position() };
      });
      this._save(`pins:${this._viewKey}`, this._pins);
    });

    cy.on("viewport", () => {
      this._closeMenu();
      this._scheduleScrollbars();
    });
    cy.on("position", () => this._scheduleScrollbars());

    host.querySelector(".hcm-zoom").addEventListener("click", (ev) => {
      const zoom = ev.target.closest("button")?.dataset.zoom;
      if (zoom === "in") this.zoomBy(1.4);
      else if (zoom === "out") this.zoomBy(1 / 1.4);
      else if (zoom === "fit") this.fit();
    });
    this._els.menu.addEventListener("click", (ev) => {
      const item = ev.target.closest("button[data-key]");
      if (!item) return;
      const id = this._els.menu.dataset.ci || null;
      this._closeMenu();
      this._runMenu(item.dataset.key, id);
    });
    this._els.info.addEventListener("click", (ev) => {
      const key = ev.target.closest("button[data-key]")?.dataset.key;
      const id = this._els.info.dataset.ci;
      if (key === "menu") {
        const rect = ev.target.getBoundingClientRect();
        const box = this._els.cy.getBoundingClientRect();
        this._openMenu(this._cy.getElementById(id), { x: rect.left - box.left, y: rect.top - box.top });
      } else if (key) this._runMenu(key, id);
    });
    this._els.chips.addEventListener("click", (ev) => {
      const key = ev.target.closest("button[data-key]")?.dataset.key;
      if (key) this._runMenu(key, null);
    });
    // Close the menu on a click elsewhere or Escape.
    host.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") this._closeMenu();
    });
    this._outside = (ev) => {
      if (!ev.composedPath().includes(this._els.menu)) this._closeMenu();
    };
    window.addEventListener("pointerdown", this._outside, true);
    this._setupScrollbar(this._els.h, "x");
    this._setupScrollbar(this._els.v, "y");
  }

  // --- context menu ---------------------------------------------------------

  _menuItems(node) {
    if (!node) {
      return [
        ["fit", "map_fit"],
        ["relayout", "map_relayout"],
        this._highlighted ? ["clear", "map_menu_clear"] : null,
        this.hiddenCount ? ["show_hidden", "map_menu_show_hidden", { n: this.hiddenCount }] : null,
      ].filter(Boolean);
    }
    const hasBranch = node.outgoers("edge").not(".t-depends_on").nonempty();
    return [
      ["details", "map_menu_details"],
      ["center", "map_menu_center"],
      ["relations", "map_menu_relations"],
      ["focus", "map_menu_focus"],
      "-",
      ["hide", "map_menu_hide"],
      hasBranch ? ["hide_branch", "map_menu_hide_branch"] : null,
      this._pins[node.id()] ? ["unpin", "map_menu_unpin"] : null,
      ...this._extraItems(node.id()).map((item) => ["extra", item.label, null, item]),
    ].filter(Boolean);
  }

  _openMenu(node, pos) {
    const menu = this._els.menu;
    const items = this._menuItems(node);
    this._menuExtra = [];
    menu.innerHTML = items
      .map((item) => {
        if (item === "-") return "<hr>";
        const [key, label, vars, extra] = item;
        if (extra) {
          this._menuExtra.push(extra);
          return `<button data-key="extra:${this._menuExtra.length - 1}">${escapeHtml(extra.label)}</button>`;
        }
        return `<button data-key="${key}">${this._t(label, vars)}</button>`;
      })
      .join("");
    menu.dataset.ci = node ? node.id() : "";
    if (node && !node.selected()) this._onSelect(node.id(), false);
    menu.hidden = false;
    const box = this._els.cy.getBoundingClientRect();
    const x = Math.min(pos.x, box.width - menu.offsetWidth - 4);
    const y = pos.y + menu.offsetHeight > box.height ? Math.max(0, pos.y - menu.offsetHeight) : pos.y;
    menu.style.left = `${Math.max(0, x)}px`;
    menu.style.top = `${y}px`;
    menu.querySelector("button")?.focus({ preventScroll: true });
  }

  _closeMenu() {
    if (this._els && !this._els.menu.hidden) this._els.menu.hidden = true;
  }

  _runMenu(key, id) {
    if (key.startsWith("extra:")) {
      this._menuExtra?.[Number(key.slice(6))]?.run();
      return;
    }
    switch (key) {
      case "details":
        this._onSelect(id, true);
        break;
      case "center":
        this.center(id);
        break;
      case "relations":
        this.highlight(id);
        break;
      case "focus":
        this._onFocus(id);
        break;
      case "hide":
        this.hide(id);
        break;
      case "hide_branch":
        this.hide(id, true);
        break;
      case "unpin":
        delete this._pins[id];
        this._save(`pins:${this._viewKey}`, this._pins);
        break;
      case "fit":
        this.fit();
        break;
      case "relayout":
        this.rearrange();
        break;
      case "clear":
        this.clearHighlight();
        break;
      case "show_hidden":
        this.showHidden();
        break;
    }
  }

  // --- info card and chips --------------------------------------------------

  _showInfo(id) {
    const info = this._els?.info;
    if (!info) return;
    const node = id ? this._cy.getElementById(id) : null;
    if (!node || node.empty() || node.hasClass("hidden")) {
      info.hidden = true;
      return;
    }
    const text = this._describe(id) || {};
    info.dataset.ci = id;
    info.innerHTML = `<div class="hcm-info-text"><strong>${escapeHtml(text.title || id)}</strong>
      ${text.sub ? `<span>${escapeHtml(text.sub)}</span>` : ""}</div>
      <button data-key="details">${this._t("map_menu_details")}</button>
      <button data-key="relations">${this._t("map_menu_relations")}</button>
      <button data-key="menu" title="${this._t("map_menu_more")}">⋯</button>`;
    info.hidden = false;
  }

  _updateHiddenChip() {
    const chips = this._els?.chips;
    if (!chips) return;
    const parts = [];
    if (this._highlighted) parts.push(`<button data-key="clear">${this._t("map_menu_clear")}</button>`);
    const n = this.hiddenCount;
    if (n) parts.push(`<button data-key="show_hidden">${this._t("map_menu_show_hidden", { n })}</button>`);
    chips.innerHTML = parts.join("");
  }

  // --- scrollbars -----------------------------------------------------------

  // The whole drawing plus the current view; the thumbs show which part of it
  // is on screen and can be dragged like normal scrollbars.
  _world() {
    const cy = this._cy;
    const box = cy.elements().not(".hidden").boundingBox();
    const ext = cy.extent();
    if (!Number.isFinite(box.x1)) return { ext, world: ext };
    const pad = 40;
    const world = {
      x1: Math.min(box.x1 - pad, ext.x1),
      y1: Math.min(box.y1 - pad, ext.y1),
      x2: Math.max(box.x2 + pad, ext.x2),
      y2: Math.max(box.y2 + pad, ext.y2),
    };
    world.w = world.x2 - world.x1;
    world.h = world.y2 - world.y1;
    return { ext, world };
  }

  _scheduleScrollbars() {
    if (this._barFrame || !this._cy) return;
    this._barFrame = requestAnimationFrame(() => {
      this._barFrame = null;
      this._updateScrollbars();
    });
  }

  _updateScrollbars() {
    if (!this._cy || !this._els) return;
    const { ext, world } = this._world();
    for (const [bar, axis] of [[this._els.h, "x"], [this._els.v, "y"]]) {
      const size = axis === "x" ? world.w : world.h;
      const view = axis === "x" ? ext.w : ext.h;
      const start = axis === "x" ? ext.x1 - world.x1 : ext.y1 - world.y1;
      const full = view >= size - 1;
      bar.classList.toggle("off", full);
      const track = axis === "x" ? bar.clientWidth : bar.clientHeight;
      const length = Math.max(24, (view / size) * track);
      const offset = (start / size) * (track - length) / Math.max(1e-6, 1 - view / size);
      const thumb = bar.firstElementChild;
      if (axis === "x") {
        thumb.style.width = `${length}px`;
        thumb.style.left = `${Number.isFinite(offset) ? offset : 0}px`;
      } else {
        thumb.style.height = `${length}px`;
        thumb.style.top = `${Number.isFinite(offset) ? offset : 0}px`;
      }
    }
  }

  _setupScrollbar(bar, axis) {
    const thumb = bar.firstElementChild;
    const scale = () => {
      // Model units per pixel of thumb movement.
      const { ext, world } = this._world();
      const size = axis === "x" ? world.w : world.h;
      const view = axis === "x" ? ext.w : ext.h;
      const track = axis === "x" ? bar.clientWidth : bar.clientHeight;
      const length = Math.max(24, (view / size) * track);
      return (size - view) / Math.max(1, track - length);
    };
    const panModel = (delta) => {
      const z = this._cy.zoom();
      this._cy.panBy(axis === "x" ? { x: -delta * z, y: 0 } : { x: 0, y: -delta * z });
    };
    thumb.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      thumb.setPointerCapture(ev.pointerId);
      let last = axis === "x" ? ev.clientX : ev.clientY;
      const factor = scale();
      const move = (e) => {
        const now = axis === "x" ? e.clientX : e.clientY;
        panModel((now - last) * factor);
        last = now;
      };
      const up = () => {
        thumb.removeEventListener("pointermove", move);
        thumb.removeEventListener("pointerup", up);
        thumb.removeEventListener("pointercancel", up);
      };
      thumb.addEventListener("pointermove", move);
      thumb.addEventListener("pointerup", up);
      thumb.addEventListener("pointercancel", up);
    });
    // A click on the track jumps one screen in that direction.
    bar.addEventListener("pointerdown", (ev) => {
      if (ev.target !== bar) return;
      const rect = thumb.getBoundingClientRect();
      const before = axis === "x" ? ev.clientX < rect.left : ev.clientY < rect.top;
      const { ext } = this._world();
      panModel((before ? -0.9 : 0.9) * (axis === "x" ? ext.w : ext.h));
    });
  }
}

const KEEP_CLASSES = ["faded", "linked", "hidden"];

const escapeHtml = (value) =>
  String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const OVERLAY_CSS = `
  .hcm-cy { position: absolute; left: 0; top: 0; right: 12px; bottom: 12px; }
  .hcm-bar { position: absolute; background: rgba(127, 127, 127, 0.08); }
  .hcm-bar.off .hcm-thumb { display: none; }
  .hcm-h { left: 0; right: 12px; bottom: 0; height: 12px; }
  .hcm-v { top: 0; bottom: 12px; right: 0; width: 12px; }
  .hcm-thumb { position: absolute; border-radius: 6px; background: rgba(127, 127, 127, 0.45); cursor: grab; touch-action: none; }
  .hcm-thumb:hover, .hcm-thumb:active { background: rgba(127, 127, 127, 0.7); }
  .hcm-h .hcm-thumb { top: 2px; height: 8px; }
  .hcm-v .hcm-thumb { left: 2px; width: 8px; }
  .hcm-zoom { position: absolute; top: 8px; right: 22px; display: flex; flex-direction: column; gap: 4px; }
  .hcm-zoom button, .hcm-chips button, .hcm-info button, .hcm-menu button {
    font: inherit; font-size: 13px; cursor: pointer; color: var(--primary-text-color, #212121);
    background: var(--card-background-color, #fff); border: 1px solid var(--divider-color, #ddd); border-radius: 6px;
  }
  .hcm-zoom button { width: 30px; height: 30px; font-size: 16px; padding: 0; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.15); }
  .hcm-chips { position: absolute; top: 8px; left: 8px; display: flex; gap: 6px; flex-wrap: wrap; }
  .hcm-chips button { padding: 4px 10px; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.15); }
  .hcm-info {
    position: absolute; left: 8px; bottom: 20px; max-width: calc(100% - 80px); display: flex; gap: 8px; align-items: center;
    flex-wrap: wrap; padding: 8px 10px; border-radius: 8px; background: var(--card-background-color, #fff);
    border: 1px solid var(--divider-color, #ddd); box-shadow: 0 2px 8px rgba(0, 0, 0, 0.2); font-size: 13px;
  }
  .hcm-info-text { display: flex; flex-direction: column; min-width: 0; margin-right: 4px; }
  .hcm-info-text span { color: var(--secondary-text-color, #727272); }
  .hcm-info button { padding: 4px 10px; }
  .hcm-menu {
    position: absolute; z-index: 5; min-width: 200px; padding: 4px 0; display: flex; flex-direction: column;
    background: var(--card-background-color, #fff); border: 1px solid var(--divider-color, #ddd); border-radius: 8px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25);
  }
  .hcm-menu button { border: none; border-radius: 0; text-align: left; padding: 8px 14px; background: transparent; }
  .hcm-menu button:hover, .hcm-menu button:focus { background: rgba(127, 127, 127, 0.15); outline: none; }
  .hcm-menu hr { border: none; border-top: 1px solid var(--divider-color, #ddd); margin: 4px 0; width: 100%; }
`;
