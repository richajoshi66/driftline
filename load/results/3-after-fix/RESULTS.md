# Load test: ingestion, alone and under read load

Measured by `load/ingest-and-read.js` (k6 v2.4.0) against the API and
PostgreSQL on one laptop, replay speed 14400×, a backlog of 60 s. Written by the
script's `handleSummary`; do not edit by hand.

Run on 2026-12-25; k6 timed the whole run at 310 s.

## Catching up a backlog

Ticks back to back until the replay caught up, each applying up to 2,000 events.
The rate divides events by the time the ticks themselves took.

| | |
|---|---|
| Ticks | 6 |
| Events applied | 10136 |
| Time inside those ticks | 14.0 s |
| Events per second | 722 |
| Tick time, median / p95 / max | 2573 ms / 3255 ms / 3404 ms |

## Ticking once a second, with visitors reading

| | |
|---|---|
| Ticks | 181 |
| Ticks that found one running and returned at once | 16 |
| Events applied | 30702 |
| Events per tick, median / p95 / max | 85 / 458 / 1999 |
| Tick failures | 0.00% |
| Visitor requests | 4584 |
| Visitor request failures | 0.00% |
| Peak visitors | 54 |

| Request | Median | p95 | p99 | Max |
|---|---|---|---|---|
| Tick (POST /internal/tick) | 304 ms | 1319 ms | 2415 ms | 2613 ms |
| All visitor reads | 13 ms | 118 ms | 390 ms | 695 ms |
| GET /cases/metrics | 19 ms | 146 ms | 402 ms | 635 ms |
| GET /cases | 12 ms | 140 ms | 390 ms | 634 ms |
| GET /clock | 9 ms | 90 ms | 365 ms | 601 ms |
| GET /replays | 4 ms | 50 ms | 172 ms | 518 ms |
| GET /session | 10 ms | 131 ms | 515 ms | 695 ms |
| GET /shipments | 28 ms | 121 ms | 290 ms | 683 ms |

## Thresholds

| Metric | Rule | Result |
|---|---|---|
| `http_req_duration{name:GET /cases/metrics}` | `p(95)<500` | met |
| `http_req_duration{name:GET /shipments}` | `p(95)<500` | met |
| `http_req_failed{scenario:visitors}` | `rate<0.01` | met |
| `http_req_duration{name:GET /cases}` | `p(95)<500` | met |
| `http_reqs{scenario:visitors}` | `count>0` | met |
| `http_req_duration{scenario:visitors}` | `p(95)<500` | met |
| `tick_duration` | `p(95)<1000` | **missed** |
| `http_req_duration{name:GET /replays}` | `p(95)<500` | met |
| `http_req_failed{scenario:ingest}` | `rate<0.01` | met |
| `http_req_duration{name:GET /clock}` | `p(95)<500` | met |
| `http_req_duration{name:GET /session}` | `p(95)<500` | met |
