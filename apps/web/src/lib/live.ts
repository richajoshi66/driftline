// What the console knows from the stream, as a pure reducer so it can be tested
// without a browser. The stream sends a `clock` frame on every poll and one
// notification per event; a new epoch means the replay looped and started again.

export type Connection = "connecting" | "live" | "reconnecting" | "offline";

export interface Live {
  connection: Connection;
  epoch: number | null;
  datasetTime: string | null;
  /** Orders changed recently, with the wall time (ms) each last changed. */
  recent: Record<string, number>;
  /** Bumped whenever the replay restarts, so views can drop what they hold. */
  restarts: number;
}

export type Action =
  | { type: "open" }
  | { type: "lost"; closed: boolean }
  | { type: "clock"; epoch: number; datasetTime: string; now: number }
  | { type: "changed"; epoch: number; orderId: string; now: number }
  | { type: "restarted"; epoch: number };

export const HIGHLIGHT_MS = 4000;

export const initial: Live = {
  connection: "connecting",
  epoch: null,
  datasetTime: null,
  recent: {},
  restarts: 0,
};

function restart(state: Live, epoch: number): Live {
  return { ...state, epoch, recent: {}, restarts: state.restarts + 1 };
}

function fresh(recent: Record<string, number>, now: number): Record<string, number> {
  const kept = Object.entries(recent).filter(([, at]) => now - at < HIGHLIGHT_MS);
  return kept.length === Object.keys(recent).length ? recent : Object.fromEntries(kept);
}

export function reduce(state: Live, action: Action): Live {
  switch (action.type) {
    case "open":
      return { ...state, connection: "live" };
    case "lost":
      return { ...state, connection: action.closed ? "offline" : "reconnecting" };
    case "restarted":
      return restart(state, action.epoch);
    case "clock": {
      const moved = state.epoch !== null && action.epoch !== state.epoch;
      const next = moved ? restart(state, action.epoch) : { ...state, epoch: action.epoch };
      return {
        ...next,
        connection: "live",
        datasetTime: action.datasetTime,
        recent: fresh(next.recent, action.now),
      };
    }
    case "changed": {
      if (state.epoch !== null && action.epoch !== state.epoch) return state;
      return { ...state, recent: { ...state.recent, [action.orderId]: action.now } };
    }
  }
}
