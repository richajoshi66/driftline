# 4. Replay real orders through an event log, with as-of features computed beforehand

Date: 2026-12-24. Status: accepted.

## Context

The console needs a world in which things keep happening. The design calls for a replay of real historical orders on an accelerated clock, advanced lazily (no always-on process, decision 3 of the design), with every event appended to a PostgreSQL event log and scored as it happens. Three questions had to be answered: where the replayed future lives, how each event's features are computed, and which orders are scored.

## Options considered for the future

1. **Read the raw data at each tick.** That would put the CSVs and the delivery times inside the API's reach, which is exactly what the leakage work prevents everywhere else.
2. **A script table, private to the simulator.** `replay_orders` holds the window's orders with their whole future: delivery times and the features for each moment. Only `driftline.sim` may import it, which is architecture rule `sim-script-private`, with two canaries. Everything else, including the API, sees the event log, which the tick writes one instant at a time.

## Options considered for features at an event

1. **Rebuild them from the event log as events arrive.** This is what a live system would do. Here it means a second feature builder that has to agree with the first, plus every pre-window outcome the history features need (a seller's last 90 days) loaded as events. It is a lot of new, unverified code for a demo world.
2. **Compute them beforehand with the verified builder.** `build_features` is tested equal to the as-of reference view, on random worlds and on real orders. Computed for each order at each moment it reaches, the features are by construction what was known then. The tick only reads them and scores them with the model in service at that instant (decision record 3).

## Options considered for which orders are scored

1. **The evaluation populations.** These drop cancelled orders and orders without a gradable outcome. That uses information nobody has at checkout.
2. **Every order that reaches a moment.** At purchase, every order in the window. At handover, every valid handover before the promised day. A handover after the promised day is late by rule and is not scored, as in the model card. A handover stamped before its own purchase is a data error and is skipped.

## Decision

Option 2 in all three. The window is 1 May to 26 June 2018 (56 days, adjustable): it contains the truckers' strike and the collapse of the late rate in June, and it falls inside the final holdout, so the models a visitor sees scoring orders are the models the holdout evaluated. A tick applies at most `sim_max_events_per_tick` events (default 2,000). Measured on the real window: 12,016 orders, and a full catch-up of 44,530 events in 39 seconds over 23 ticks of at most 2,000 events, the slowest 2.9 seconds. A visit therefore stays fast however long the world sat idle; it catches up over the next few ticks.

## Consequences

- The replay shows what a live system built this way would have shown. It does not prove that a live feature pipeline exists: that pipeline is not built, and the README says so.
- Cancelled orders are scored and shown, as they would be live. They are never delivered, so when their promised day ends they raise an exception event. The holdout did not score them, so the console shows orders the evaluation left out.
- Orders with no item rows are left out of the replay (25 in the window). None of Olist's 775 such orders was delivered: the missing items record the order's fate, which a live system could not see at checkout. Scored anyway, every item feature is missing and the model extrapolates to 0.998, which put them at the top of the queue. The evaluation never scored them: the holdout window has none in either scored population.
- Each pass through the window is an epoch. When the clock loops, the previous epoch's shipments, events, scores and notifications are deleted, and a `clock.restarted` notification tells the console to start again.
- The console hears about changes by polling the outbox once a second over server-sent events, not through `LISTEN/NOTIFY`. Polling survives a restarted API and a pooled connection, and a client that reconnects with `Last-Event-ID` gets every notification it missed. The cost is up to a second of delay, which a replay at 60× does not notice.
- Dataset times are naive local times, as Olist records them. The event log stores them without an offset, and the API says so.
