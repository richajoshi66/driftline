import { describe, expect, it } from "vitest";
import { known, label, ordered, value } from "./factors";
import { datasetTime, percent, promisedDay, warning, windowRange } from "./format";

describe("dataset times", () => {
  it("are read as written, whatever the browser's zone", () => {
    expect(datasetTime("2018-05-21T09:36:05.480580")).toBe("Mon 21 May 2018, 09:36");
    expect(datasetTime("2018-06-01T00:00:00")).toBe("Fri 1 Jun 2018, 00:00");
  });

  it("name the promised day, not the midnight that ends it", () => {
    expect(promisedDay("2018-06-05T00:00:00")).toBe("4 Jun");
    expect(promisedDay("2018-06-01T00:00:00")).toBe("31 May");
  });

  it("show the window with its exclusive end", () => {
    expect(windowRange("2018-05-01", "2018-06-26")).toBe("1 May – 26 Jun 2018");
  });
});

describe("warning", () => {
  it.each([
    [350.4, "14 d 14 h left"],
    [48, "2 d left"],
    [30.2, "30 h left"],
    [0.4, "under 1 h left"],
    [0, "ended just now"],
    [-5.5, "ended 5 h ago"],
  ])("%s hours reads %s", (hours, text) => {
    expect(warning(hours)).toBe(text);
  });
});

describe("percent", () => {
  it.each([
    [0.9751, "98%"],
    [0.1219, "12%"],
    [0.042, "4.2%"],
    [0.0004, "<0.1%"],
  ])("%s reads %s", (p, text) => {
    expect(percent(p)).toBe(text);
  });
});

describe("factors", () => {
  it("have plain names and units", () => {
    expect(label("seller_late_rate_90d")).toBe("Seller's late rate, 90 days");
    expect(value({ feature: "seller_late_rate_90d", value: 0.1834, contribution: 0.4 })).toBe(
      "18.3%",
    );
    expect(value({ feature: "distance_km", value: 1432.7, contribution: 0.2 })).toBe("1,433 km");
    expect(value({ feature: "customer_state", value: "RJ", contribution: 0.2 })).toBe("RJ");
    expect(value({ feature: "volume_l", value: null, contribution: -0.1 })).toBe("not known");
    expect(value({ feature: "purchase_weekday", value: 0, contribution: 0 })).toBe("Monday");
  });

  it("fall back to the raw name for a feature the console does not know", () => {
    expect(known("new_feature")).toBe(false);
    expect(label("new_feature")).toBe("new feature");
  });

  it("put what raised the risk first", () => {
    const sorted = ordered([
      { feature: "a", value: 1, contribution: -0.5 },
      { feature: "b", value: 1, contribution: 0.9 },
      { feature: "c", value: 1, contribution: 0.1 },
    ]);
    expect(sorted.map((f) => f.feature)).toEqual(["b", "c", "a"]);
  });
});
