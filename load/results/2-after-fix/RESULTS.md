# Load test: ingestion, alone and under read load

Measured by `load/ingest-and-read.js` (k6 v2.4.0) against the API and
PostgreSQL on one laptop, replay speed 14400×, a backlog of 60 s. Written by the
script's `handleSummary`; do not edit by hand.

Run on 2026-12-25; k6 timed the whole run at 308 s.

## Catching up a backlog

Ticks back to back until the replay caught up, each applying up to 2,000 events.
The rate divides events by the time the ticks themselves took.

| | |
|---|---|
| Ticks | 6 |
| Events applied | 10522 |
| Time inside those ticks | 20.6 s |
| Events per second | 512 |
| Tick time, median / p95 / max | 3354 ms / 6259 ms / 6739 ms |

## Ticking once a second, with visitors reading

| | |
|---|---|
| Ticks | 181 |
| Events applied | 30324 |
| Events per tick, median / p95 / max | 89 / 368 / 1999 |
| Tick failures | 0.00% |
| Visitor requests | 4632 |
| Visitor request failures | 0.00% |
| Peak visitors | 54 |

| Request | Median | p95 | p99 | Max |
|---|---|---|---|---|
| Tick (POST /internal/tick) | 247 ms | 634 ms | 2387 ms | 2735 ms |
| All visitor reads | 10 ms | 32 ms | 56 ms | 305 ms |
| GET /cases/metrics | 16 ms | 33 ms | 59 ms | 179 ms |
| GET /cases | 10 ms | 26 ms | 57 ms | 107 ms |
| GET /clock | 7 ms | 24 ms | 45 ms | 169 ms |
| GET /replays | 3 ms | 9 ms | 21 ms | 166 ms |
| GET /session | 8 ms | 25 ms | 68 ms | 305 ms |
| GET /shipments | 24 ms | 40 ms | 63 ms | 191 ms |

## Thresholds

| Metric | Rule | Result |
|---|---|---|
| `http_req_failed{scenario:ingest}` | `rate<0.01` | met |
| `http_req_failed{scenario:visitors}` | `rate<0.01` | met |
| `http_req_duration{name:GET /cases}` | `p(95)<500` | met |
| `http_req_duration{name:GET /replays}` | `p(95)<500` | met |
| `http_req_duration{name:GET /session}` | `p(95)<500` | met |
| `http_req_duration{name:GET /cases/metrics}` | `p(95)<500` | met |
| `http_req_duration{name:GET /shipments}` | `p(95)<500` | met |
| `http_reqs{scenario:visitors}` | `count>0` | met |
| `http_req_duration{name:GET /clock}` | `p(95)<500` | met |
| `http_req_duration{scenario:visitors}` | `p(95)<500` | met |
| `tick_duration` | `p(95)<1000` | met |
