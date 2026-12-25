// Which icon a vehicle gets.
import assert from "node:assert/strict";
import test from "node:test";

import { guessIcon } from "../../custom_components/homecmdb/frontend/homecmdb-icons.js";

const icon = (ci) => guessIcon({ ci_class: "vehicle", integrations: [], ...ci });

test("cars, e-bikes and motorcycles", () => {
  assert.equal(icon({ name: "Model Y" }), "mdi:car");
  assert.equal(icon({ name: "Light of my life" }), "mdi:car");
  assert.equal(icon({ name: "Performance Line", integrations: ["bosch_ebike"] }), "mdi:bicycle-electric");
  assert.equal(icon({ name: "Motorcycle" }), "mdi:motorbike");
});
