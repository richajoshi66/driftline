// Event ingestion, alone and under read load, against the API and PostgreSQL on
// this machine. A tick applies the events that fell due (at most 2,000), scores
// them, opens cases and writes the outbox, in one transaction.
//
//   catchup:  after the replay has run unticked for BACKLOG_SECONDS, tick back to
//             back until it has caught up. Every tick is full, so this measures
//             how fast ingestion can go, timed from the ticks themselves.
//   ingest:   then the scheduler's tick once a second, as an eager scheduler would.
//   visitors: meanwhile, people reading the console: the session, the queue, the
//             cases waiting, the clock, the cost tiles and the replays.
//
// Run it as load/README.md says. The summary (results/summary.json and
// results/RESULTS.md) is written by handleSummary below, from k6's own numbers.
import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.API_URL || "http://127.0.0.1:8011";
const SECRET = __ENV.TICK_SECRET;
const SPEED = __ENV.SIM_SPEED || "unknown";
const OUT = __ENV.OUT_DIR || "results";

if (!SECRET) throw new Error("set TICK_SECRET to the API's DRIFTLINE_TICK_SECRET");

const BACKLOG = Number(__ENV.BACKLOG_SECONDS || 60);

const ticks = new Counter("ticks");
const busyTicks = new Counter("busy_ticks");
const applied = new Counter("events_applied");
const perTick = new Trend("events_per_tick");
const tickTime = new Trend("tick_duration", true);
const catchupEvents = new Counter("catchup_events");
const catchupTicks = new Counter("catchup_ticks");
const catchupTime = new Trend("catchup_tick_duration", true);
const catchupMs = new Counter("catchup_ms");

const READS = [
  ["/api/v1/shipments?limit=50", "GET /shipments"],
  ["/api/v1/cases?state=waiting&limit=50", "GET /cases"],
  ["/api/v1/clock", "GET /clock"],
  ["/api/v1/cases/metrics", "GET /cases/metrics"],
  ["/api/v1/replays", "GET /replays"],
];

// k6 reports a tagged metric only if a threshold names it: one per request.
const perRequest = Object.fromEntries(
  [...READS.map(([, name]) => name), "GET /session"].map((name) => [
    `http_req_duration{name:${name}}`,
    ["p(95)<500"],
  ]),
);

export const options = {
  setupTimeout: `${BACKLOG + 60}s`,
  scenarios: {
    catchup: {
      executor: "per-vu-iterations",
      exec: "catchup",
      vus: 1,
      iterations: 1,
      maxDuration: "1m",
    },
    ingest: {
      executor: "constant-arrival-rate",
      exec: "ingest",
      startTime: "1m",
      rate: 1,
      timeUnit: "1s",
      duration: "3m",
      preAllocatedVUs: 4,
      maxVUs: 8,
    },
    visitors: {
      executor: "ramping-vus",
      exec: "visit",
      startTime: "1m",
      startVUs: 0,
      stages: [
        { duration: "30s", target: 50 },
        { duration: "2m", target: 50 },
        { duration: "30s", target: 0 },
      ],
    },
  },
  thresholds: {
    "http_req_failed{scenario:visitors}": ["rate<0.01"],
    "http_req_failed{scenario:ingest}": ["rate<0.01"],
    "http_reqs{scenario:visitors}": ["count>0"],
    "http_req_duration{scenario:visitors}": ["p(95)<500"],
    tick_duration: ["p(95)<1000"],
    ...perRequest,
  },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "p(99)", "max"],
};

const tick = () =>
  http.post(`${BASE}/internal/tick`, null, {
    headers: { "X-Tick-Secret": SECRET },
    tags: { name: "POST /internal/tick" },
  });

/** Settle the clock, then let the backlog build: nothing ticks meanwhile. */
export function setup() {
  check(tick(), { "first tick 200": (r) => r.status === 200 });
  sleep(BACKLOG);
}

export function catchup() {
  for (;;) {
    const res = tick();
    if (!check(res, { "catch-up tick 200": (r) => r.status === 200 })) return;
    catchupTicks.add(1);
    catchupEvents.add(res.json("applied"));
    catchupTime.add(res.timings.duration);
    catchupMs.add(res.timings.duration);
    if (res.json("caught_up") || res.json("restarted")) return;
  }
}

export function ingest() {
  const res = tick();
  if (check(res, { "tick 200": (r) => r.status === 200 })) {
    const n = res.json("applied");
    ticks.add(1);
    // Another tick was running (a visitor's, or the last one still going): this one did nothing.
    if (res.json("busy")) busyTicks.add(1);
    applied.add(n);
    perTick.add(n);
    tickTime.add(res.timings.duration);
  }
}


export function visit() {
  // A new visitor's first call sets the session cookie, as the console does on load.
  const session = http.get(`${BASE}/api/v1/session`, { tags: { name: "GET /session" } });
  check(session, { "session 200": (r) => r.status === 200 });
  for (const [path, name] of READS) {
    const res = http.get(`${BASE}${path}`, { tags: { name } });
    check(res, { [`${name} 200`]: (r) => r.status === 200 });
    sleep(Math.random() * 2 + 1);
  }
}

const ms = (v) => (v === undefined ? "–" : `${v.toFixed(0)} ms`);

function row(label, m) {
  const v = m ? m.values : {};
  return `| ${label} | ${ms(v.med)} | ${ms(v["p(95)"])} | ${ms(v["p(99)"])} | ${ms(v.max)} |`;
}

const count = (m) => (m ? m.values.count : 0);

export function handleSummary(data) {
  const m = data.metrics;
  const seconds = data.state.testRunDurationMs / 1000;
  const spread = m.events_per_tick ? m.events_per_tick.values : {};
  const failed = (tag) => m[`http_req_failed{scenario:${tag}}`]?.values.rate ?? 0;
  const thresholds = Object.entries(m)
    .filter(([, metric]) => metric.thresholds)
    .flatMap(([name, metric]) =>
      Object.entries(metric.thresholds).map(
        ([rule, t]) => `| \`${name}\` | \`${rule}\` | ${t.ok ? "met" : "**missed**"} |`,
      ),
    );
  const byName = Object.keys(m)
    .filter((k) => k.startsWith("http_req_duration{name:"))
    .sort()
    .map((k) => row(k.slice("http_req_duration{name:".length, -1), m[k]));

  const inside = count(m.catchup_ms) / 1000;
  const caughtUp = count(m.catchup_events);
  const md = `# Load test: ingestion, alone and under read load

Measured by \`load/ingest-and-read.js\` (k6 ${__ENV.K6_VERSION || ""}) against the API and
PostgreSQL on one laptop, replay speed ${SPEED}×, a backlog of ${BACKLOG} s. Written by the
script's \`handleSummary\`; do not edit by hand.

Run on ${new Date().toISOString().slice(0, 10)}; k6 timed the whole run at ${seconds.toFixed(0)} s.

## Catching up a backlog

Ticks back to back until the replay caught up, each applying up to 2,000 events.
The rate divides events by the time the ticks themselves took.

| | |
|---|---|
| Ticks | ${count(m.catchup_ticks)} |
| Events applied | ${caughtUp} |
| Time inside those ticks | ${inside.toFixed(1)} s |
| Events per second | ${inside > 0 ? (caughtUp / inside).toFixed(0) : "–"} |
| Tick time, median / p95 / max | ${ms(m.catchup_tick_duration?.values.med)} / ${ms(m.catchup_tick_duration?.values["p(95)"])} / ${ms(m.catchup_tick_duration?.values.max)} |

## Ticking once a second, with visitors reading

| | |
|---|---|
| Ticks | ${count(m.ticks)} |
| Ticks that found one running and returned at once | ${count(m.busy_ticks)} |
| Events applied | ${count(m.events_applied)} |
| Events per tick, median / p95 / max | ${spread.med?.toFixed(0) ?? "–"} / ${spread["p(95)"]?.toFixed(0) ?? "–"} / ${spread.max?.toFixed(0) ?? "–"} |
| Tick failures | ${(failed("ingest") * 100).toFixed(2)}% |
| Visitor requests | ${count(m["http_reqs{scenario:visitors}"]) || "–"} |
| Visitor request failures | ${(failed("visitors") * 100).toFixed(2)}% |
| Peak visitors | ${m.vus_max?.values.max ?? "–"} |

| Request | Median | p95 | p99 | Max |
|---|---|---|---|---|
${row("Tick (POST /internal/tick)", m.tick_duration)}
${row("All visitor reads", m["http_req_duration{scenario:visitors}"])}
${byName.join("\n")}

## Thresholds

| Metric | Rule | Result |
|---|---|---|
${thresholds.join("\n")}
`;
  return {
    stdout: md,
    [`${OUT}/summary.json`]: JSON.stringify(data, null, 1),
    [`${OUT}/RESULTS.md`]: md,
  };
}
