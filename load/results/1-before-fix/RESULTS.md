# Load test: ingestion, alone and under read load

Measured by `load/ingest-and-read.js` (k6 v2.4.0) against the API and
PostgreSQL on one laptop, replay speed 14400×, a backlog of 60 s. Written by the
script's `handleSummary`; do not edit by hand.

Run on 2026-12-25; k6 timed the whole run at 328 s.

## Catching up a backlog

Ticks back to back until the replay caught up, each applying up to 2,000 events.
The rate divides events by the time the ticks themselves took.

| | |
|---|---|
| Ticks | 6 |
| Events applied | 10413 |
| Time inside those ticks | 17.4 s |
| Events per second | 597 |
| Tick time, median / p95 / max | 2856 ms / 4703 ms / 5172 ms |

## Ticking once a second, with visitors reading

| | |
|---|---|
| Ticks | 9 |
| Events applied | 4987 |
| Events per tick, median / p95 / max | 152 / 1999 / 1999 |
| Tick failures | 85.94% |
| Visitor requests | 748 |
| Visitor request failures | 31.95% |
| Peak visitors | 58 |

| Request | Median | p95 | p99 | Max |
|---|---|---|---|---|
| Tick (POST /internal/tick) | 52114 ms | 59356 ms | 59397 ms | 59407 ms |
| All visitor reads | 9116 ms | 21793 ms | 28314 ms | 35573 ms |
| GET /cases/metrics | 10058 ms | 17388 ms | 25487 ms | 30394 ms |
| GET /cases | 7890 ms | 15142 ms | 18505 ms | 19466 ms |
| GET /clock | 19140 ms | 27537 ms | 29138 ms | 29843 ms |
| GET /replays | 300 ms | 1624 ms | 2178 ms | 2924 ms |
| GET /session | 7212 ms | 14399 ms | 17148 ms | 18571 ms |
| GET /shipments | 13660 ms | 22792 ms | 29831 ms | 35573 ms |

## Thresholds

| Metric | Rule | Result |
|---|---|---|
| `http_req_duration{name:GET /clock}` | `p(95)<500` | **missed** |
| `http_req_duration{name:GET /replays}` | `p(95)<500` | **missed** |
| `http_req_duration{scenario:visitors}` | `p(95)<500` | **missed** |
| `http_req_failed{scenario:visitors}` | `rate<0.01` | **missed** |
| `http_req_duration{name:GET /shipments}` | `p(95)<500` | **missed** |
| `http_reqs{scenario:visitors}` | `count>0` | met |
| `http_req_duration{name:GET /session}` | `p(95)<500` | **missed** |
| `http_req_duration{name:GET /cases}` | `p(95)<500` | **missed** |
| `http_req_duration{name:GET /cases/metrics}` | `p(95)<500` | **missed** |
| `http_req_failed{scenario:ingest}` | `rate<0.01` | **missed** |
| `tick_duration` | `p(95)<1000` | **missed** |
