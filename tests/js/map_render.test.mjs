// The map itself, with Cytoscape without a screen.
import assert from "node:assert/strict";
import test, { afterEach } from "node:test";

import cytoscape from "../../custom_components/homecmdb/frontend/vendor/cytoscape.esm.min.js";
import { LAYERS, NetworkMap } from "../../custom_components/homecmdb/frontend/homecmdb-map.js";

globalThis.requestAnimationFrame = () => 0;

const rel = (from_ci, type, to_ci, source = "home_assistant") => ({ from_ci, to_ci, type, source });
const relations = [
  rel("host", "connected_to", "router", "router"),
  rel("ap", "connected_to", "router", "router"),
  rel("hypervisor", "runs_on", "host"),
  rel("router", "runs_on", "hypervisor"),
  rel("nas", "runs_on", "hypervisor"),
  ...Array.from({ length: 60 }, (_, i) => rel(`phone${i}`, "connected_to", "ap", "wifi")),
];
const makeItem = (id) => ({ ci_id: id, name: id, ci_class: "hardware", online: true, wan: {} });
const items = [...new Set(relations.flatMap((r) => [r.from_ci, r.to_ci]))].map(makeItem);

const graph = (cis, rels, focus = null) =>
  NetworkMap.graph(cis, new Map(cis.map((ci) => [ci.ci_id, ci])), rels, () => null, {
    isolated: false,
    layers: new Set(LAYERS),
    focus,
  });

// Cytoscape keeps a timer running until it is destroyed.
const open = [];
afterEach(() => open.splice(0).forEach((cy) => cy.destroy()));

const makeMap = (arrangement) => {
  const map = new NetworkMap({ replaceChildren() {} }, { onSelect() {} });
  map._cy = cytoscape({ headless: true, styleEnabled: true });
  open.push(map._cy);
  map.arrangement = arrangement;
  map.invalidate();
  return map;
};
const spots = (map) => new Map(map._cy.nodes().map((n) => [n.id(), { ...n.position() }]));
const piledUp = (map) => {
  const all = [...spots(map).values()];
  return all.filter((p, i) => all.some((q, j) => j < i && Math.abs(p.x - q.x) < 40 && Math.abs(p.y - q.y) < 40)).length;
};

for (const arrangement of ["clusters", "tree"]) {
  // The panel announces another view; many new items at once count as one too.
  for (const [focus, announced] of [["nas", false], ["phone1", false], ["nas", true], ["ap", true]]) {
    test(`${arrangement}: back from the branch of ${focus}${announced ? "" : " (not announced)"} gives the same map again`, async () => {
      const map = makeMap(arrangement);
      await map.render(graph(items, relations), {});
      const before = spots(map);
      if (announced) map.invalidate();
      await map.render(graph(items, relations, focus), {});
      assert.ok(map._cy.nodes().length < items.length);
      assert.equal(piledUp(map), 0);
      if (announced) map.invalidate();
      await map.render(graph(items, relations), {});
      assert.equal(piledUp(map), 0);
      assert.deepEqual(spots(map), before);
    });
  }

  test(`${arrangement}: a new item does not move the others`, async () => {
    const map = makeMap(arrangement);
    await map.render(graph(items, relations), {});
    const before = spots(map);
    // The filter was touched without changing the map: no later surprise.
    map.invalidate();
    await map.render(graph(items, relations), {});
    await map.render(graph([...items, makeItem("new")], [...relations, rel("new", "connected_to", "ap", "wifi")]), {});
    const after = spots(map);
    assert.ok(after.delete("new"));
    assert.deepEqual(after, before);
  });
}

test("the branch of a host leaves out the router that runs on it", () => {
  const ids = graph(items, relations, "host")
    .filter((e) => e.group === "nodes" && !e.classes.includes("context"))
    .map((e) => e.data.id);
  assert.deepEqual(ids.sort(), ["host", "hypervisor", "nas"]);
});
