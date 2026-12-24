import { expect, it } from "vitest";
import source from "../../../api/src/driftline/ml/features.py?raw";
import { known } from "./factors";

// The console names every feature the model can cite. A feature added to the
// API without a plain name here fails this test instead of showing a raw id.
it("has a plain name for every feature the API defines", () => {
  const names = [...source.matchAll(/Feature\(\s*"(\w+)"/g)].map((m) => m[1] ?? "");
  expect(names.length).toBeGreaterThan(20);
  expect(names.filter((name) => !known(name))).toEqual([]);
});
