# Ticks queued behind the lock, found by the load test

Date: 2026-12-25. Impact: none in service, since nothing is deployed. On the deployed design
it would have stalled the console whenever a tick ran long.

## What happened

The first load test after the catch-up phase was added ([load/](../../load/README.md), run 1)
replayed at 14,400× while about 50 visitors read the console. It failed almost everything:
86% of scheduler ticks failed, a third of visitor requests failed, and visitor reads had a p95
of 21.8 s. The same test at 7,200× earlier in the day had passed, because at that speed no tick
was long enough to expose the fault.

Two faults combined.

**1. Every tick waited for the lock, and visitors tick too.** A tick takes a PostgreSQL
advisory lock (`pg_advisory_xact_lock`) so that two ticks never interleave. That part is right.
But the queue and the clock endpoints also advance the world on a visit, at most every 5 s,
judged by `last_tick_at`. That column only changes when a tick commits. While one large tick
ran (2,000 events took 3 to 5 s), every visitor read of the queue or the clock saw a stale
`last_tick_at`, started its own tick, and waited on the lock holding a pooled connection. Once
the pool's 15 connections were held by waiting ticks, every other request queued for a
connection, including reads that never tick. When the lock came free, the queued ticks ran one
after another, each holding it again.

**2. Scoring ran on the event loop.** A tick scores purchases and handovers with pandas and
numpy inside the async request handler. While that ran, the process served nothing else. The
replays endpoint reads only from memory, yet its p95 was 1.6 s.

## Why it matters

The design accepted that a visitor's tick could be slow. It did not consider that the many
requests arriving during a slow tick would each wait for it. A queue of waiting ticks holds
connections, and connections are the shared resource every request needs. The lock was correct
for safety and wrong for liveness.

## What changed

- `tick(..., wait=False)` takes the lock with `pg_try_advisory_xact_lock` and returns `None` at
  once when another tick holds it. A visit uses it (`maybe_tick`) and reads what is committed,
  which is at most one tick behind. The scheduler's `POST /internal/tick` uses it too and
  answers `busy: true`, since the tick already running is doing the work. Before the very first
  tick there is nothing to read, so only then does a visit wait.
- Scoring runs in a worker thread (`asyncio.to_thread`). Only one tick runs at a time, so the
  models are never used by two threads at once.
- Tests: `test_a_visit_and_the_scheduler_do_not_wait_for_a_running_tick` holds the lock from a
  second connection, and `test_a_scheduler_tick_that_finds_one_running_says_so_at_once` checks
  the API's answer.
- `python -m driftline.sim.world restart` empties the replayed world, so every load run starts
  from a fresh epoch.

After the fix, two runs had no failed requests and visitor p95s of 32 and 118 ms. One target is
still missed in one of those runs: tick p95 1,319 ms against 1 s. [load/README.md](../../load/README.md)
reports it.

## Lesson

A lock that serialises work also serialises everyone who waits for it. When the waiting is
optional, as it is here, because a skipped tick is caught up by the next, try the lock and move
on. A test at the expected load would not have found this. Running at 240 times the deployed
speed made one tick long enough to show it.
