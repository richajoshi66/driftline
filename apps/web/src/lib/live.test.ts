import { describe, expect, it } from "vitest";
import { HIGHLIGHT_MS, initial, reduce, type Action, type Live } from "./live";

const run = (...actions: Action[]): Live => actions.reduce(reduce, initial);

describe("the live state", () => {
  it("is live once the stream opens or a clock frame arrives", () => {
    expect(run({ type: "open" }).connection).toBe("live");
    const state = run({ type: "clock", epoch: 1, datasetTime: "2018-05-21T09:36:00", now: 0 });
    expect(state.connection).toBe("live");
    expect(state.datasetTime).toBe("2018-05-21T09:36:00");
  });

  it("tells a dropped stream that will retry from one that gave up", () => {
    expect(run({ type: "open" }, { type: "lost", closed: false }).connection).toBe("reconnecting");
    expect(run({ type: "open" }, { type: "lost", closed: true }).connection).toBe("offline");
  });

  it("remembers changed orders for a few seconds", () => {
    const state = run(
      { type: "clock", epoch: 1, datasetTime: "2018-05-21T09:36:00", now: 0 },
      { type: "changed", epoch: 1, orderId: "a", now: 100 },
      { type: "changed", epoch: 1, orderId: "b", now: 3000 },
      { type: "clock", epoch: 1, datasetTime: "2018-05-21T09:37:00", now: 100 + HIGHLIGHT_MS },
    );
    expect(Object.keys(state.recent)).toEqual(["b"]);
  });

  it("starts again when the replay loops, by notice or by a new epoch on the clock", () => {
    const noticed = run(
      { type: "clock", epoch: 1, datasetTime: "2018-06-25T23:59:00", now: 0 },
      { type: "changed", epoch: 1, orderId: "a", now: 0 },
      { type: "restarted", epoch: 2 },
    );
    expect(noticed).toMatchObject({ epoch: 2, recent: {}, restarts: 1 });

    const seen = run(
      { type: "clock", epoch: 1, datasetTime: "2018-06-25T23:59:00", now: 0 },
      { type: "clock", epoch: 2, datasetTime: "2018-05-01T00:01:00", now: 1 },
    );
    expect(seen).toMatchObject({ epoch: 2, restarts: 1 });
  });

  it("ignores a change from an epoch that has already ended", () => {
    const state = run(
      { type: "clock", epoch: 2, datasetTime: "2018-05-01T00:01:00", now: 0 },
      { type: "changed", epoch: 1, orderId: "old", now: 1 },
    );
    expect(state.recent).toEqual({});
  });
});
