# Load test

A [k6](https://k6.io) test of event ingestion, alone and while about 50 visitors read the
console, run against the API and PostgreSQL on one laptop. It runs by hand, not in CI. The
results below are copied from the files the script wrote in [results/](results/).

## What it measures

Ingestion is the tick (`POST /internal/tick`). In one transaction, under an advisory lock, a
tick applies the replayed events that fell due (at most 2,000), scores purchases and handovers
with the model in service, opens cases and writes the outbox for the live stream.

The test has three phases:

1. **Backlog.** The replay runs for 60 s with nothing ticking.
2. **Catch-up.** Ticks back to back until the replay has caught up. Every tick is full, so this
   phase measures how fast ingestion can go. The rate is events divided by the time spent
   inside those ticks, which a laptop going to sleep cannot distort.
3. **Steady load.** For three minutes the scheduler ticks once a second. Meanwhile up to 50
   visitors each open a session and then read the queue, the cases waiting, the clock, the cost
   tiles and the replays, pausing 1 to 3 s between requests.

The replay runs at **14,400×**, four dataset hours per second, so each tick has real work. The
deployed speed is 60×, which is 240 times less.

**Not tested here: the Redis Streams adapter.** The blueprint planned this test against a Redis
adapter behind the event-bus interface. That adapter was cut to version 1.1, as the blueprint's
cut line allows, so the test runs against the PostgreSQL event log, the only one that exists.

## Results

| | Run 1, before the fix | Run 2, after | Run 3, after |
|---|---|---|---|
| Catch-up, events per second | 597 | 512 | 722 |
| Steady ticks / events applied | 9 / 4,987 | 181 / 30,324 | 181 / 30,702 |
| Tick failures | 85.94% | 0.00% | 0.00% |
| Tick p95 | 59,356 ms | 634 ms | 1,319 ms |
| Visitor reads p95 | 21,793 ms | 32 ms | 118 ms |
| Visitor request failures | 31.95% | 0.00% | 0.00% |
| Thresholds met | 1 of 11 | 11 of 11 | 10 of 11 |

All three runs were on 25 December 2026, with k6 v2.4.0.

**Run 1 found a design fault.** Visitors' requests tick too, at most every 5 s, and every tick
waited for the advisory lock. While one large tick held the lock, each visitor read of the
queue or the clock started its own tick and waited behind it, holding a pooled connection.
Once the pool ran out, every request waited, even the ones that never tick. Scoring also ran on
the event loop, so a large tick stalled requests that never touch the database.
[Postmortem 0002](../docs/postmortems/0002-ticks-queued-behind-the-lock.md) has the detail.

**The fix** makes ticks never wait. A visit or a scheduler tick that finds another tick running
returns at once: the visitor reads what is committed, and the scheduler gets `busy: true`.
Scoring moved to a worker thread. In run 3, 16 of the 181 scheduler ticks returned busy.

**One miss remains.** In run 3 the tick p95 was 1,319 ms, against a target of 1 s. Run 2 met
the target at 634 ms on the same code, so the laptop's own variance is part of it. A full
2,000-event tick took 2.6 to 3.4 s in run 3's catch-up, and the steady phase starts with the
backlog that built up after the catch-up, so some full ticks fall in the steady phase too. That
is a likely cause, not one checked tick by tick. Nothing waits on a slow tick any more. Lowering
`DRIFTLINE_SIM_MAX_EVENTS_PER_TICK` would shorten them, but that has not been measured either.

**Headroom.** Run 3's 60-second backlog held 10,136 events, about 42 per dataset hour. At the
deployed 60× that is under one event per second, against a measured 512 to 722 per second
when catching up.

## Run it

From `apps/api`, with the dev database seeded
([AGENTS.md](../AGENTS.md#commands)):

```bash
uv run python -m driftline.sim.world restart      # empty the replayed world: a fresh epoch 1
DRIFTLINE_SIM_SPEED=14400 DRIFTLINE_TICK_SECRET=<any local value> \
  uv run uvicorn driftline.main:create_app --factory --port 8011 --loop asyncio:SelectorEventLoop
```

Then from `load/`, with [k6](https://grafana.com/docs/k6/latest/set-up/install-k6/) installed:

```bash
TICK_SECRET=<the same value> SIM_SPEED=14400 OUT_DIR=results/4 \
  k6 run --include-system-env-vars ingest-and-read.js
```

The script writes `RESULTS.md` and `summary.json` to `OUT_DIR`. The whole run takes about five
and a half minutes.
