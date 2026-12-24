// Where the items of the network map go. Plain calculations without
// Cytoscape or the DOM, so they are easy to test (tests/js/).
//
// The map is a web of relations. To draw it calmly every item gets one place:
// under its "anchor", the item it belongs to most. Together the anchors form
// a forest; the layouts below place that forest without overlap and with
// short lines. Relations outside the forest are drawn, but faintly.

// Which relation decides where an item goes, strongest first. A container
// belongs with its Compose project rather than with Docker, a network card
// with its machine rather than with the VM it is passed to, a VM with its
// host rather than with the router.
const RANK = { part_of: 0, runs_on: 1, connected_to: 3, passthrough_to: 6, reads: 7, depends_on: 8 };
const rankOf = (r) => {
  if (r.type !== "connected_to") return RANK[r.type] ?? 9;
  if (r.source === "wifi" || r.source === "zigbee_mesh") return 2;
  return r.source === "router" ? 4 : 3;
};
const HOSTING = new Set(["part_of", "runs_on"]);

// The router is the top of the network: the item most others reach the
// network through directly. It gets no anchor itself, so a router that runs
// as a VM on a host behind that same router does not become a circle.
export const findRoot = (ids, relations, isRouter) => {
  const count = new Map();
  for (const r of relations) {
    if (r.source === "router" && ids.has(r.from_ci) && ids.has(r.to_ci)) {
      count.set(r.to_ci, (count.get(r.to_ci) || 0) + 1);
    }
  }
  const known = [...ids].find((id) => isRouter(id));
  if (known) return known;
  return [...count].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))[0]?.[0] ?? null;
};

// ids: Set of item ids; relations: [{from_ci, to_ci, type, source}].
// Returns Map id -> anchor id (items at the top are left out).
export function anchors(ids, relations, isRouter = () => false) {
  const root = findRoot(ids, relations, isRouter);
  const up = new Map();
  const above = (id, target) => {
    for (let at = id; at !== undefined; at = up.get(at)) if (at === target) return true;
    return false;
  };
  relations
    .filter((r) => r.from_ci !== r.to_ci && r.from_ci !== root && ids.has(r.from_ci) && ids.has(r.to_ci))
    .map((r) => ({ from: r.from_ci, to: r.to_ci, rank: rankOf(r) }))
    .sort((a, b) => a.rank - b.rank || (a.from < b.from ? -1 : a.from > b.from ? 1 : a.to < b.to ? -1 : 1))
    .forEach(({ from, to }) => {
      if (!up.has(from) && !above(to, from)) up.set(from, to);
    });
  // What is still loose but used by something else (a meter that is read, a
  // thermostat a service needs) goes next to its user.
  for (const r of relations) {
    if (r.type !== "depends_on" && r.type !== "reads") continue;
    const { from_ci: user, to_ci: used } = r;
    if (used === root || up.has(used) || !ids.has(user) || !ids.has(used) || above(user, used)) continue;
    up.set(used, user);
  }
  return up;
}

// Relations that add a line but say nothing new: a second relation between
// the same two items, or "runs on Docker" for a container whose Compose
// project already runs on Docker. Returns a Set of relation objects.
export function impliedRelations(relations) {
  const implied = new Set();
  const best = new Map();
  for (const r of relations) {
    if (r.type === "depends_on" || r.type === "reads" || r.type === "passthrough_to") continue;
    const pair = `${r.from_ci}|${r.to_ci}`;
    const other = best.get(pair);
    if (!other) best.set(pair, r);
    else if (rankOf(r) < rankOf(other)) {
      implied.add(other);
      best.set(pair, r);
    } else implied.add(r);
  }
  const hosts = new Map();
  for (const r of relations) {
    if (!HOSTING.has(r.type) || r.from_ci === r.to_ci) continue;
    if (!hosts.has(r.from_ci)) hosts.set(r.from_ci, new Set());
    hosts.get(r.from_ci).add(r.to_ci);
  }
  for (const r of relations) {
    if (r.type !== "runs_on") continue;
    // Another way to the same host, through something in between.
    const seen = new Set([r.from_ci, r.to_ci]);
    const stack = [...(hosts.get(r.from_ci) || [])].filter((id) => id !== r.to_ci);
    while (stack.length) {
      const id = stack.pop();
      if (seen.has(id)) continue;
      seen.add(id);
      const next = hosts.get(id);
      if (next?.has(r.to_ci)) {
        implied.add(r);
        break;
      }
      stack.push(...(next || []));
    }
  }
  return implied;
}

// Room for one item with its name below it.
const CELL_W = 92;
const CELL_H = 62;
// Extra room below a hub: its name is larger.
const HUB_ROOM = 14;

// nodes: [{id, label, up}]. Anchors outside the list do not count.
function forest(nodes) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const children = new Map(nodes.map((n) => [n.id, []]));
  const roots = [];
  for (const n of nodes) (byId.has(n.up) ? children.get(n.up) : roots).push(n);
  const size = new Map();
  const count = (n) => {
    const total = children.get(n.id).reduce((sum, c) => sum + count(c), 1);
    size.set(n.id, total);
    return total;
  };
  roots.forEach(count);
  const order = (a, b) =>
    size.get(b.id) - size.get(a.id) ||
    a.label.localeCompare(b.label, undefined, { numeric: true }) ||
    (a.id < b.id ? -1 : 1);
  for (const list of children.values()) list.sort(order);
  roots.sort(order);
  const split = (list) => ({
    hubs: list.filter((n) => children.get(n.id).length),
    leaves: list.filter((n) => !children.get(n.id).length),
  });
  return { roots, split, childrenOf: (n) => split(children.get(n.id)) };
}

// The n cells of a brick pattern closest to the middle.
function cells(n, skipMiddle) {
  const reach = Math.ceil(Math.sqrt(n)) + 2;
  const all = [];
  for (let row = -reach; row <= reach; row++) {
    for (let col = -reach; col <= reach; col++) {
      if (skipMiddle && row === 0 && col === 0) continue;
      all.push({ x: (col + (row % 2 ? 0.5 : 0)) * CELL_W, y: row * CELL_H + (skipMiddle && row > 0 ? HUB_ROOM : 0) });
    }
  }
  return all
    .sort((a, b) => Math.hypot(a.x, a.y) - Math.hypot(b.x, b.y) || a.y - b.y || a.x - b.x)
    .slice(0, n)
    .sort((a, b) => a.y - b.y || a.x - b.x);
}

// A block is a set of placed items plus the strips (one per row) they fill;
// blocks are moved against each other until the strips just do not touch.
const strips = (points) => {
  const rows = new Map();
  for (const { x, y } of points) {
    const row = rows.get(y);
    if (!row) rows.set(y, { x1: x - CELL_W / 2, x2: x + CELL_W / 2, y1: y - CELL_H / 2, y2: y + CELL_H / 2 });
    else {
      row.x1 = Math.min(row.x1, x - CELL_W / 2);
      row.x2 = Math.max(row.x2, x + CELL_W / 2);
    }
  }
  return [...rows.values()];
};
const GAP = 24;
const hits = (a, b, dx, dy) =>
  a.some((r) =>
    b.some(
      (s) => r.x1 < s.x2 + dx + GAP && s.x1 + dx < r.x2 + GAP && r.y1 < s.y2 + dy + GAP && s.y1 + dy < r.y2 + GAP,
    ),
  );
const middle = (rows) => ({
  x: (Math.min(...rows.map((r) => r.x1)) + Math.max(...rows.map((r) => r.x2))) / 2,
  y: (Math.min(...rows.map((r) => r.y1)) + Math.max(...rows.map((r) => r.y2))) / 2,
});

// How far the line from hub to hub runs over items of other hubs.
const crossed = (rows, dx, dy) => {
  const steps = Math.ceil(Math.hypot(dx, dy) / 30);
  let over = 0;
  for (let i = 1; i < steps; i++) {
    const x = (dx * i) / steps;
    const y = (dy * i) / steps;
    if (rows.some((r) => x > r.x1 && x < r.x2 && y > r.y1 && y < r.y2)) over += 30;
  }
  return over;
};

// Put block b (its hub at 0,0) as close as possible to the hub of block a.
function attach(a, b, aspect) {
  const mid = middle(b.rows);
  const others = a.rows.slice(a.own);
  let best = null;
  for (let step = 0; step < 48; step++) {
    const angle = (step / 48) * 2 * Math.PI;
    for (let far = CELL_H; far < 20000; far += 24) {
      const dx = Math.cos(angle) * far * aspect;
      const dy = Math.sin(angle) * far;
      if (best && Math.hypot(dx / aspect, dy) > best.score) break;
      if (hits(a.rows, b.rows, dx, dy)) continue;
      const score = Math.hypot(dx / aspect, dy) + 0.6 * Math.hypot((dx + mid.x) / aspect, dy + mid.y) + crossed(others, dx, dy);
      if (!best || score < best.score) best = { score, dx, dy };
      break;
    }
  }
  const { dx, dy } = best;
  for (const [id, p] of b.at) a.at.set(id, { x: p.x + dx, y: p.y + dy });
  for (const r of b.rows) a.rows.push({ x1: r.x1 + dx, x2: r.x2 + dx, y1: r.y1 + dy, y2: r.y2 + dy });
}

// Every hub (router, access point, bridge, host) in the middle of its own
// items, the hubs that hang on it around that. aspect: width / height of the
// screen, so the drawing fills it.
export function clusterLayout(nodes, { aspect = 1.6 } = {}) {
  const { roots, split, childrenOf } = forest(nodes);
  const stretch = Math.min(3, Math.max(0.6, aspect));
  const build = (hub, { hubs, leaves }) => {
    const spots = cells(leaves.length, Boolean(hub));
    const at = new Map(leaves.map((leaf, i) => [leaf.id, spots[i]]));
    if (hub) at.set(hub.id, { x: 0, y: 0 });
    const block = { at, rows: strips([...at.values()]) };
    block.own = block.rows.length;
    for (const child of hubs) attach(block, build(child, childrenOf(child)), stretch);
    return block;
  };
  const top = split(roots);
  if (!top.hubs.length) return build(null, top).at;
  const [first, ...rest] = top.hubs;
  const all = build(first, childrenOf(first));
  for (const hub of rest) attach(all, build(hub, childrenOf(hub)), stretch);
  // Items without any anchor: one block of their own.
  if (top.leaves.length) attach(all, build(null, { hubs: [], leaves: top.leaves }), stretch);
  return all.at;
}

// From left to right: router, what hangs on it, and so on. Items with
// nothing below them share a block, otherwise 80 sensors make the drawing
// 80 rows high.
export function treeLayout(nodes, { aspect = 1.6 } = {}) {
  const { roots, split, childrenOf } = forest(nodes);
  const LEVEL = 170;
  const place = (perRow) => {
    const at = new Map();
    let width = 0;
    const below = ({ hubs, leaves }, x, y) => {
      let bottom = y;
      const cols = perRow;
      leaves.forEach((leaf, i) => {
        const p = { x: x + (i % cols) * CELL_W, y: y + Math.floor(i / cols) * CELL_H };
        at.set(leaf.id, p);
        width = Math.max(width, p.x);
      });
      if (leaves.length) bottom += Math.ceil(leaves.length / cols) * CELL_H + GAP / 2;
      for (const hub of hubs) {
        at.set(hub.id, { x, y: bottom });
        width = Math.max(width, x);
        bottom = Math.max(bottom + CELL_H, below(childrenOf(hub), x + LEVEL, bottom)) + GAP / 2;
      }
      return bottom;
    };
    const height = below(split(roots), 0, 0);
    return { at, size: Math.max((width + CELL_W) / aspect, height) };
  };
  // Wider blocks make the drawing lower: take what shows largest on screen.
  let best = null;
  for (let perRow = 4; perRow <= 40; perRow++) {
    const result = place(perRow);
    if (!best || result.size < best.size) best = result;
  }
  return best.at;
}

// Boxes [{key, w, h}] in rows, in the given order, with the row length that
// shows them largest on the screen. Returns Map key -> {x, y} (top left).
export function shelves(boxes, { aspect = 1.6, gap = 110 } = {}) {
  const fill = (wide) => {
    const at = new Map();
    let x = 0;
    let y = 0;
    let row = 0;
    let width = 0;
    for (const b of boxes) {
      if (x && x + b.w > wide) {
        x = 0;
        y += row + gap;
        row = 0;
      }
      at.set(b.key, { x, y });
      width = Math.max(width, x + b.w);
      x += b.w + gap;
      row = Math.max(row, b.h);
    }
    return { at, size: Math.max(width / aspect, y + row) };
  };
  const total = boxes.reduce((sum, b) => sum + b.w + gap, 0);
  let best = null;
  for (let step = 1; step <= 40; step++) {
    const result = fill((total * step) / 40);
    if (!best || result.size < best.size) best = result;
  }
  return best.at;
}
