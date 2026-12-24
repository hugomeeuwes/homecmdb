// Run with: node --test tests/js/   (pytest runs it too, see test_map_layouts.py)
import assert from "node:assert/strict";
import test from "node:test";

import {
  anchors,
  clusterLayout,
  impliedRelations,
  shelves,
  treeLayout,
} from "../../custom_components/homecmdb/frontend/homecmdb-map-layouts.js";

const rel = (from_ci, type, to_ci, source = "home_assistant") => ({ from_ci, to_ci, type, source });

// A router that runs as a VM on a host behind that same router, a NAS VM
// with Docker, an access point with clients and a bridge with many sensors.
const relations = [
  rel("host", "connected_to", "router", "router"),
  rel("ap", "connected_to", "router", "router"),
  rel("nas", "connected_to", "router", "router"),
  rel("router", "connected_to", "ap", "wifi"),
  rel("hypervisor", "runs_on", "host"),
  rel("router", "runs_on", "hypervisor"),
  rel("nas", "runs_on", "hypervisor"),
  rel("docker", "runs_on", "nas"),
  rel("compose", "runs_on", "docker"),
  rel("container", "runs_on", "docker"),
  rel("container", "part_of", "compose"),
  rel("container", "connected_to", "compose"),
  rel("photos", "depends_on", "compose", "manual"),
  rel("heating", "depends_on", "photos", "manual"),
  rel("heating", "depends_on", "thermostat", "manual"),
  rel("bridge", "connected_to", "ap", "wifi"),
  ...Array.from({ length: 200 }, (_, i) => rel(`sensor${i}`, "connected_to", "bridge")),
  ...Array.from({ length: 30 }, (_, i) => rel(`phone${i}`, "connected_to", "ap", "wifi")),
];
const ids = new Set(relations.flatMap((r) => [r.from_ci, r.to_ci]));
const up = anchors(ids, relations);
const nodes = [...ids, "loose1", "loose2"].map((id) => ({ id, label: id, up: up.get(id) }));

test("every item hangs under what it belongs to most, without circles", () => {
  assert.equal(up.get("router"), undefined);
  assert.equal(up.get("host"), "router");
  assert.equal(up.get("nas"), "hypervisor");
  assert.equal(up.get("container"), "compose");
  assert.equal(up.get("photos"), "compose");
  // Nothing to hang on itself: next to what needs it.
  assert.equal(up.get("thermostat"), "heating");
  for (const id of ids) {
    const seen = new Set();
    for (let at = id; at; at = up.get(at)) {
      assert.ok(!seen.has(at), `circle at ${at}`);
      seen.add(at);
    }
    assert.ok(seen.has("router"), `${id} is not connected to the router`);
  }
});

test("lines that say nothing new are left out", () => {
  const implied = [...impliedRelations(relations)].map((r) => `${r.from_ci} ${r.type} ${r.to_ci}`);
  assert.deepEqual(implied.sort(), ["container connected_to compose", "container runs_on docker"]);
});

for (const [name, layout] of [
  ["clusters", clusterLayout],
  ["tree", treeLayout],
]) {
  test(`${name}: everything placed, no overlap, same result every time`, () => {
    const at = layout(nodes, { aspect: 2 });
    assert.equal(at.size, nodes.length);
    const spots = [...at.values()];
    for (let i = 0; i < spots.length; i++) {
      for (let j = 0; j < i; j++) {
        const free = Math.abs(spots[i].x - spots[j].x) >= 45 || Math.abs(spots[i].y - spots[j].y) >= 45;
        assert.ok(free, `${nodes[i].id} and ${nodes[j].id} overlap`);
      }
    }
    assert.deepEqual([...layout([...nodes].reverse(), { aspect: 2 })].sort(), [...at].sort());
  });
}

test("empty and single-item maps work", () => {
  assert.equal(clusterLayout([]).size, 0);
  assert.equal(treeLayout([]).size, 0);
  assert.equal(clusterLayout([{ id: "a", label: "a" }]).size, 1);
});

test("group boxes do not overlap", () => {
  const boxes = Array.from({ length: 12 }, (_, i) => ({ key: `k${i}`, w: 100 + i * 60, h: 80 + (i % 4) * 90 }));
  const at = shelves(boxes, { aspect: 2 });
  for (const a of boxes) {
    for (const b of boxes) {
      if (a === b) continue;
      const p = at.get(a.key);
      const q = at.get(b.key);
      assert.ok(p.x + a.w <= q.x || q.x + b.w <= p.x || p.y + a.h <= q.y || q.y + b.h <= p.y);
    }
  }
});
