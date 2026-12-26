// A small API built from responses recorded from the real one (fixtures/README.md),
// with a stream the test controls: frames pushed here go out on the next poll.
import { readFileSync } from "node:fs";
import type { Page, Request } from "@playwright/test";

const fixture = (name: string): unknown =>
  JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
/** The replays the API serves are files in the repo: read the same ones. */
const replayFile = (name: string): unknown =>
  JSON.parse(
    readFileSync(new URL(`../../api/evals/agent/replays/${name}`, import.meta.url), "utf8"),
  );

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

export interface CaseFixture {
  case: { id: string; order_id: string; state: string; [key: string]: unknown };
  [key: string]: unknown;
}
interface CaseListFixture {
  total: number;
  items: { id: string; state: string; [key: string]: unknown }[];
  [key: string]: unknown;
}

const caseFixture = (name: string) => fixture(name) as CaseFixture;
/** Three cases waiting for a decision, and one the agent could not plan. */
export const CASES = {
  a: caseFixture("case-a.json"),
  b: caseFixture("case-b.json"),
  c: caseFixture("case-c.json"),
  blocked: caseFixture("case-blocked.json"),
  unstarted: caseFixture("case-unstarted.json"),
};
const UNSTARTED_RUN = caseFixture("case-unstarted-run.json");
interface SessionFixture {
  live_runs_left: number;
  next_run_at: string | null;
  csrf_token: string;
  [key: string]: unknown;
}
const SESSION = fixture("session.json") as SessionFixture;
/** What each case became after the decision the recorder made on it. */
const AFTER: Record<string, { action: string; result: CaseFixture }> = {
  [CASES.a.case.id]: { action: "approve", result: caseFixture("case-a-approved.json") },
  [CASES.b.case.id]: { action: "edit", result: caseFixture("case-b-edited.json") },
  [CASES.c.case.id]: { action: "reject", result: caseFixture("case-c-rejected.json") },
};
const LISTS: Record<string, CaseListFixture> = {
  waiting: fixture("cases-waiting.json") as CaseListFixture,
  open: fixture("cases-open.json") as CaseListFixture,
  all: fixture("cases-all.json") as CaseListFixture,
};

export interface Decision {
  role: string;
  action: string;
  position?: number;
  actions?: Record<string, unknown>[];
  reason?: string;
}

export interface MockApi {
  requests: string[];
  /** Change an order's score, as a tick would, and announce it on the stream. */
  rescore: (orderId: string, p: number) => void;
  /** Loop the replay: a new epoch, announced on the stream. */
  restart: () => void;
  /** Answer every request as an API without a database would. */
  noDatabase: () => void;
  /** Every decision the console sent, in order. */
  decisions: Decision[];
  /** Use up the visitor's live runs for the day. */
  noRunsLeft: () => void;
  /** Writes that came without the session's CSRF token. */
  refused: string[];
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

  const details = new Map<string, CaseFixture>(
    [CASES.a, CASES.b, CASES.c, CASES.blocked, CASES.unstarted].map((d) => [
      d.case.id,
      structuredClone(d),
    ]),
  );
  const session = structuredClone(SESSION);
  const decided = new Set<string>();

  const error = (status: number, code: string, message: string) =>
    json({ error: { code, message, correlation_id: "test" } }, status);

  // The API's own checks, for the decisions the journeys try.
  const decide = (id: string, body: Decision) => {
    const detail = details.get(id);
    const after = AFTER[id];
    if (!detail || !after) return error(404, "not_found", "No such case.");
    if (decided.has(id)) return error(409, "conflict", "This case is not waiting for a decision.");
    if (body.action === "reject" && !body.reason?.trim()) {
      return error(422, "invalid_decision", "Say why: the reason is shown on similar cases.");
    }
    const proposals = detail.proposals as { position: number; cost: string; approver: string }[];
    const chosen = proposals.find((p) => p.position === body.position);
    if (body.action !== "reject" && chosen?.approver === "manager" && body.role !== "manager") {
      return error(
        403,
        "forbidden",
        `This option costs ${chosen.cost} BRL: a manager must approve it.`,
      );
    }
    if (body.action !== after.action) {
      return error(500, "unexpected", `no recording of ${body.action} for this case`);
    }
    decided.add(id);
    details.set(id, after.result);
    return json(after.result);
  };

  const list = (group: string) => {
    const base = LISTS[group] ?? LISTS.all;
    if (!base) throw new Error("no case lists recorded");
    const items = base.items
      .map((item) => (decided.has(item.id) ? { ...item, ...details.get(item.id)?.case } : item))
      .map((item) =>
        item.id === CASES.unstarted.case.id ? { ...item, ...details.get(item.id)?.case } : item,
      )
      .filter((item) => group === "all" || !decided.has(item.id));
    return {
      ...base,
      total: base.total - (group === "all" ? 0 : base.items.length - items.length),
      items,
    };
  };

  // POST /cases/{id}/run: the recorder ran this case once, and it blocked.
  const run = (id: string) => {
    const detail = details.get(id);
    if (!detail) return error(404, "not_found", "No such case.");
    if (detail.case.state !== "opened" || detail.case.blocked_reason) {
      return error(409, "conflict", "The agent has already started on this case.");
    }
    if (session.live_runs_left <= 0) {
      return error(
        429,
        "run_limit",
        "You have started 5 cases in the last 24 hours, the most a visitor may.",
      );
    }
    if (id !== CASES.unstarted.case.id) {
      return error(500, "unexpected", "no recording of a run for this case");
    }
    session.live_runs_left -= 1;
    details.set(id, UNSTARTED_RUN);
    return json(UNSTARTED_RUN);
  };

  const api: MockApi = {
    decisions: [],
    requests: [],
    refused: [],
    noRunsLeft() {
      session.live_runs_left = 0;
      session.next_run_at = "2026-12-26T09:30:00+00:00";
    },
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
    // Writes need the session's CSRF token, as the real API checks it.
    if (request.method() === "POST" && request.headers()["x-csrf-token"] !== SESSION.csrf_token) {
      api.refused.push(url.pathname);
      return route.fulfill(error(403, "csrf", "This request needs a session and its CSRF token."));
    }
    if (url.pathname === "/api/v1/session") return route.fulfill(json(session));
    if (url.pathname === "/api/v1/replays") return route.fulfill(json(replayFile("index.json")));
    const replayMatch = /^\/api\/v1\/replays\/([\w-]+)$/.exec(url.pathname);
    if (replayMatch?.[1]) {
      let replay: unknown = null;
      try {
        replay = replayFile(`${replayMatch[1]}.json`);
      } catch {
        // Not recorded: answered as the API does.
      }
      return route.fulfill(replay ? json(replay) : error(404, "not_found", "No such replay."));
    }
    if (url.pathname === "/api/v1/cases/metrics") {
      return route.fulfill(json(fixture("case-metrics.json")));
    }
    const moment = url.searchParams.get("moment") === "ordered" ? "ordered" : "handed";
    if (url.pathname === "/api/v1/models/report") {
      return route.fulfill(json(fixture(`model-report-${moment}.json`)));
    }
    if (url.pathname === "/api/v1/models/drift") {
      return route.fulfill(json(fixture(`model-drift-${moment}.json`)));
    }
    const caseMatch = /^\/api\/v1\/cases\/([^/]+)(\/decision|\/run)?$/.exec(url.pathname);
    if (caseMatch?.[1]) {
      const id = decodeURIComponent(caseMatch[1]);
      if (caseMatch[2] === "/run" && request.method() === "POST") {
        return route.fulfill(run(id));
      }
      if (caseMatch[2] && request.method() === "POST") {
        const body = request.postDataJSON() as Decision;
        api.decisions.push(body);
        return route.fulfill(decide(id, body));
      }
      const detail = details.get(id);
      return route.fulfill(detail ? json(detail) : error(404, "not_found", "No such case."));
    }
    switch (url.pathname) {
      case "/api/v1/cases":
        return route.fulfill(json(list(url.searchParams.get("state") ?? "all")));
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
