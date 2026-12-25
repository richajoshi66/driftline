import { describe, expect, it } from "vitest";
import { line, linear, spread, ticks, weekLabel } from "./charts";

describe("linear", () => {
  it("maps the domain onto the range, inverted for a y axis", () => {
    const y = linear([0, 0.5], [200, 0]);
    expect(y(0)).toBe(200);
    expect(y(0.25)).toBe(100);
    expect(y.domain).toEqual([0, 0.5]);
  });

  it("maps a flat domain to the range's start rather than dividing by zero", () => {
    expect(linear([1, 1], [10, 90])(1)).toBe(10);
  });
});

describe("ticks", () => {
  it.each([
    [0.5, [0, 0.2, 0.4, 0.6]],
    [0.12, [0, 0.05, 0.1, 0.15]],
    [1, [0, 0.5, 1]],
    [0, [0]],
  ])("covers %s with round steps", (max, expected) => {
    expect(ticks(max)).toEqual(expected);
  });
});

describe("line and labels", () => {
  it("draws a path through the points in order", () => {
    expect(
      line([
        [0, 1],
        [2.25, 3],
      ]),
    ).toBe("M0.0 1.0 L2.3 3.0");
  });

  it("labels a week by its day and month", () => {
    expect(weekLabel("2017-12-04")).toBe("4 Dec");
  });
});

describe("spread", () => {
  it("leaves labels that are far enough apart where they are", () => {
    expect(spread([10, 40], 12)).toEqual([10, 40]);
  });

  it("pushes close labels apart evenly and keeps their order", () => {
    const [a = 0, b = 0] = spread([100, 104], 12);
    expect(b - a).toBeCloseTo(12);
    expect((a + b) / 2).toBeCloseTo(102);
  });
});
