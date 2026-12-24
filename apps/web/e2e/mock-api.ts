// A small API built from responses recorded from the real one (fixtures/README.md),
// with a stream the test controls: frames pushed here go out on the next poll.
import { readFileSync } from "node:fs";
import type { Page, Request } from "@playwright/test";

const fixture = (name: string): unknown =>
  JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));

export interface Item {
  order_id: string;
  p_late: number | null;
  [key: string]: unknown;
}

export interface QueuePage {
  epoch: number;
  dataset_time: string;
  total: number;
  items: Item[];
  next_cursor: string | null;
}

export const FIRST = fixture("shipments.json") as QueuePage;
export const SECOND = fixture("shipments-2.json") as QueuePage;
export const RISKY = fixture("shipments-risk.json") as QueuePage;
const CLOCK = fixture("clock.json") as { epoch: number; dataset_time: string };

export interface MockApi {
  requests: string[];
  /** Change an order's score, as a tick would, and announce it on the stream. */
  rescore: (orderId: string, p: number) => void;
  /** Loop the replay: a new epoch, announced on the stream. */
  restart: () => void;
  /** Answer every request as an API without a database would. */
  noDatabase: () => void;
}

export async function mockApi(page: Page): Promise<MockApi> {
  const first = structuredClone(FIRST);
  let epoch = CLOCK.epoch;
  let noteId = 1000;
  let frames: string[] = [];
  let broken = false;

  const json = (body: unknown, status = 200) => ({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
  const frame = (kind: string, data: object, id?: number) =>
    `${id === undefined ? "" : `id: ${id}\n`}event: ${kind}\ndata: ${JSON.stringify(data)}\n\n`;

  const api: MockApi = {
    requests: [],
    rescore(orderId, p) {
      const item = first.items.find((i) => i.order_id === orderId);
      if (!item) throw new Error(`no order ${orderId}`);
      item.p_late = p;
      first.items.sort((a, b) => (b.p_late ?? -1) - (a.p_late ?? -1));
      noteId += 1;
      frames.push(
        frame("risk.updated", { epoch, order_id: orderId, event: "handed_to_carrier" }, noteId),
      );
    },
    restart() {
      epoch += 1;
      noteId += 1;
      frames.push(frame("clock.restarted", { epoch }, noteId));
    },
    noDatabase() {
      broken = true;
    },
  };

  await page.route("**/api/v1/**", async (route, request: Request) => {
    const url = new URL(request.url());
    api.requests.push(`${url.pathname}${url.search}`);
    if (broken) {
      return route.fulfill(
        json(
          {
            error: {
              code: "database_not_configured",
              message: "This deployment has no database configured.",
              correlation_id: "test",
            },
          },
          503,
        ),
      );
    }
    switch (url.pathname) {
      case "/api/v1/clock":
        return route.fulfill(json({ ...CLOCK, epoch }));
      case "/api/v1/models/current": {
        // Recorded for the clock's month: the console must ask for that month.
        const moment = url.searchParams.get("moment");
        if (url.searchParams.get("at") !== `${CLOCK.dataset_time.slice(0, 7)}-01T00:00:00`) {
          return route.fulfill(json({ error: { code: "unexpected_at", message: "at" } }, 400));
        }
        return route.fulfill(
          json(fixture(moment === "ordered" ? "model-ordered.json" : "model-handed.json")),
        );
      }
      case "/api/v1/shipments": {
        if (url.searchParams.get("min_risk")) return route.fulfill(json(RISKY));
        if (url.searchParams.get("cursor")) return route.fulfill(json(SECOND));
        return route.fulfill(json({ ...first, epoch }));
      }
      case "/api/v1/stream": {
        // One poll per connection: the browser reconnects after `retry`, as it
        // does when the real stream reaches its time limit.
        const body =
          "retry: 200\n\n" +
          frames.join("") +
          frame("clock", { epoch, dataset_time: CLOCK.dataset_time });
        frames = [];
        return route.fulfill({ status: 200, contentType: "text/event-stream", body });
      }
      default:
        return route.fulfill(json({ error: { code: "not_found", message: "not found" } }, 404));
    }
  });
  return api;
}
