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
  operating_system: { color: "#757575", shape: "tag", size: 18 },
  application: { color: "#757575", shape: "tag", size: 16 },
  service: { color: "#9e9e9e", shape: "tag", size: 14 },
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
  constructor(container, { onSelect }) {
    this._container = container;
    this._onSelect = onSelect;
    this._cy = null;
    this._structure = "";
  }

  // Build the graph from the CIs the list would show, plus the devices on the
  // way up (router, mesh node, host) so every device keeps its context.
  // layers: relation layers to draw (see layerOf); focus: only this CI with
  // everything above and below it.
  // groupBy(ci) -> key or null: put the items in columns side by side (e.g.
  // per transport); items without a key join the column of most of their
  // children. groupLabel(key) names a column.
  static graph(visible, byId, allRelations, severityOf, { isolated, layers, focus, groupBy, groupLabel }) {
    const relations = allRelations.filter((r) => layers.has(layerOf(r)));
    const parents = new Map();
    const children = new Map();
    for (const r of relations) {
      if (!TREE_TYPES.has(r.type)) continue;
      if (!parents.has(r.from_ci)) parents.set(r.from_ci, []);
      parents.get(r.from_ci).push(r.to_ci);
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
    walk(shown, parents, nodes);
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
      elements.push({
        group: "nodes",
        data: { id, label, color: style.color, shape: style.shape, size: style.size, group: groups?.get(id) },
        classes: [`st-${status}`, severity ? `sev-${severity}` : "", shown.has(id) ? "" : "context"]
          .filter(Boolean)
          .join(" "),
      });
    }
    if (groups) {
      for (const key of new Set(elements.map((e) => e.data.group))) {
        elements.push({
          group: "nodes",
          data: { id: `group:${key}`, label: groupLabel ? groupLabel(key) : key, group: key, title: true },
          classes: "group-title",
          selectable: false,
        });
      }
    }
    return [...elements, ...edges];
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

  async render(elements, { selected, textColor, accent }) {
    if (!cytoscapeModule) cytoscapeModule = (await import(CYTOSCAPE_URL)).default;
    const first = !this._cy;
    if (first) this._create(textColor, accent);
    const cy = this._cy;
    cy.resize(); // the container may just have become visible
    const structure = elements.map((e) => `${e.data.id}@${e.data.group || ""}`).sort().join(",");
    const changed = structure !== this._structure;
    cy.batch(() => {
      if (changed) {
        const wanted = new Set(elements.map((e) => e.data.id));
        cy.elements().filter((el) => !wanted.has(el.id())).remove();
      }
      for (const el of elements) {
        const existing = cy.getElementById(el.data.id);
        if (existing.nonempty()) {
          existing.data(el.data);
          existing.classes(el.classes);
        } else {
          cy.add(el);
        }
      }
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
        cy.nodes().forEach((node) => {
          if (node.position("x") !== 0 || node.position("y") !== 0) return;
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
    this.select(selected);
  }

  select(id) {
    if (!this._cy) return;
    this._cy.$(":selected").unselect();
    if (id) this._cy.getElementById(id).select();
  }

  // The next structural change (e.g. another filter) gets a full layout.
  invalidate() {
    this._needsLayout = true;
  }

  relayout(randomize = true) {
    if (!this._cy) return;
    const cy = this._cy;
    const titles = cy.nodes("[?title]");
    if (titles.empty()) {
      cy.layout(layoutOptions(randomize)).run();
    } else {
      // One column per group, side by side, each laid out on its own.
      const order = (key) => {
        const i = GROUP_ORDER.indexOf(key);
        return i < 0 ? GROUP_ORDER.length : i;
      };
      const keys = titles.map((n) => n.data("group")).sort((a, b) => order(a) - order(b) || a.localeCompare(b));
      let x = 0;
      for (const key of keys) {
        const members = cy.nodes().filter((n) => n.data("group") === key && !n.data("title"));
        const width = Math.max(260, Math.sqrt(members.length) * 110);
        const part = members.union(members.edgesWith(members));
        part.layout({ ...layoutOptions(randomize), boundingBox: { x1: x, y1: 0, w: width, h: width }, fit: false }).run();
        const box = members.boundingBox();
        cy.getElementById(`group:${key}`).position({ x: x + width / 2, y: (members.nonempty() ? box.y1 : 0) - 40 });
        x += width + 120;
      }
    }
    cy.fit(undefined, 20);
  }

  fit() {
    this._cy?.fit(undefined, 20);
  }

  resize() {
    this._cy?.resize();
  }

  destroy() {
    this._cy?.destroy();
    this._cy = null;
    this._structure = "";
  }

  _create(textColor, accent) {
    this._cy = cytoscapeModule({
      container: this._container,
      minZoom: 0.1,
      maxZoom: 3,
      boxSelectionEnabled: false,
      // Keep panning smooth on small devices.
      textureOnViewport: true,
      hideEdgesOnViewport: true,
      // Sharp enough, and far cheaper on high-DPI tablets and phones.
      pixelRatio: 1,
      style: [
        {
          selector: "node",
          style: {
            "background-color": "data(color)",
            shape: "data(shape)",
            width: "data(size)",
            height: "data(size)",
            label: "data(label)",
            color: textColor,
            "font-size": 9,
            "min-zoomed-font-size": 7,
            "text-valign": "bottom",
            "text-margin-y": 3,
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
            "background-opacity": 0,
            width: 1,
            height: 1,
            "font-size": 16,
            "font-weight": "bold",
            "text-valign": "center",
            events: "no",
          },
        },
        {
          selector: "node:selected",
          style: { "overlay-color": accent, "overlay-opacity": 0.25, "overlay-padding": 6, "font-weight": "bold" },
        },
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
      ],
    });
    this._cy.on("tap", "node", (ev) => this._onSelect(ev.target.id()));
  }
}
