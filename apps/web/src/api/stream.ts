// The only module that opens the event stream (enforced by eslint). The browser's
// EventSource reconnects by itself and sends Last-Event-ID, so the API resumes
// the outbox where this tab left off.
import { url } from "./client";
import { ClockFrame, Note } from "./schemas";

export interface StreamHandlers {
  open: () => void;
  lost: (closed: boolean) => void;
  clock: (frame: ClockFrame) => void;
  changed: (note: Note) => void;
  /** A case opened or moved on. */
  cased: (note: Note) => void;
  restarted: (epoch: number) => void;
}

const CHANGES = ["risk.updated", "shipment.updated"] as const;
const CASES = ["case.opened", "case.updated"] as const;

function parse<T>(schema: { safeParse: (v: unknown) => { success: boolean; data?: T } }) {
  return (event: Event): T | undefined => {
    if (!(event instanceof MessageEvent) || typeof event.data !== "string") return undefined;
    try {
      const result = schema.safeParse(JSON.parse(event.data));
      return result.success ? result.data : undefined;
    } catch {
      return undefined;
    }
  };
}

export function openStream(on: StreamHandlers): () => void {
  const source = new EventSource(url("/api/v1/stream"));
  const clock = parse<ClockFrame>(ClockFrame);
  const note = parse<Note>(Note);
  source.onopen = on.open;
  source.onerror = () => {
    on.lost(source.readyState === EventSource.CLOSED);
  };
  source.addEventListener("clock", (event) => {
    const frame = clock(event);
    if (frame) on.clock(frame);
  });
  for (const kind of CHANGES) {
    source.addEventListener(kind, (event) => {
      const parsed = note(event);
      if (parsed) on.changed(parsed);
    });
  }
  for (const kind of CASES) {
    source.addEventListener(kind, (event) => {
      const parsed = note(event);
      if (parsed) on.cased(parsed);
    });
  }
  source.addEventListener("clock.restarted", (event) => {
    const parsed = note(event);
    if (parsed) on.restarted(parsed.epoch);
  });
  return () => {
    source.close();
  };
}
