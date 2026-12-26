# Architecture, as built

What runs, how a request and a case move through it, and where it departs from the plan in
[DESIGN.md](DESIGN.md), which was written before the build. Decisions that rejected a
reasonable alternative are in [adr/](adr/).

## The system

```mermaid
flowchart LR
    V["Visitor"] --> EDGE["Console and /api proxy<br/>(nginx, or a Cloudflare Worker)"]
    CRON["Scheduler<br/>every 5 minutes"] -->|"POST /internal/tick + secret"| API
    EDGE -->|"/api, same origin"| API["API<br/>FastAPI, one process"]
    API --> PG[("PostgreSQL<br/>event log, outbox, cases,<br/>graph checkpoints, cost ledger")]
    API -->|"model port"| GW["Model gateway<br/>budget, cassettes, spans"]
    GW -.->|"record or live mode"| GEM["Gemini"]
    API -.->|"OTLP, when set"| OBS["Trace backend"]
    GH["GitHub Actions"] -->|"CI, monthly retrain PR, deploy"| API
```

There is one service and one database, and no always-on worker. Everything happens inside a
request:

- **A visit** advances the replay, at most every 5 s, and never waits for a tick already
  running.
- **The scheduler's tick** advances the replay and then lets the agent drain its work: escalate
  timed-out proposals, recover dead runs, retry blocked cases, and start new ones within the
  day's budget.
- **A person's decision** resumes a paused case graph.

So the whole thing scales to zero on free hosting. A paused case is a checkpoint row and costs
nothing.

## The replay and the event log

```mermaid
sequenceDiagram
    participant T as Tick (visit or scheduler)
    participant S as Script (replay_orders)
    participant DB as Event log
    participant O as Outbox
    participant C as Console (SSE)
    T->>T: try the advisory lock, or return at once
    T->>S: events due in [position, now at 60×), at most 2,000
    T->>DB: append events, update shipments
    T->>T: score purchases and handovers with the model in service then (worker thread)
    T->>DB: risk scores; open cases (missed promise, late handover)
    T->>DB: at each dataset midnight: the day's review list, top 50 by risk
    T->>O: one notification per event
    T->>DB: move the position, commit
    C->>O: poll every second, resume with Last-Event-ID
```

- **The script.** `replay_orders` holds 56 days of real Olist orders, May and June 2018, with
  every order's future: when it will be approved, handed over and delivered. Its features were
  computed in advance by the evaluation's own builder, as of each scoring moment. Only
  `driftline.sim` may read it, which architecture rule 17 enforces with canaries.
- **The clock.** A clock computed from wall time places the replay. When the window ends the
  epoch increments and the world starts again.
- **Idempotence.** Applying an instant twice is impossible. Events are read from the stored
  position, and the position moves in the same transaction. The unique
  `(epoch, order_id, seq)` key backs that up.
- **The stream** is server-sent events from the outbox. A browser that reconnects with
  `Last-Event-ID` misses nothing.

## The case graph

Code decides everything that has a right answer. Models only propose and describe.

```mermaid
flowchart LR
    classDef code fill:#e8f1fb,stroke:#257de0,color:#0b1f33
    classDef model fill:#fff4e0,stroke:#b26a00,color:#3a2400
    classDef person fill:#e6f7f1,stroke:#00875a,color:#00341f
    triage["triage<br/>route by kind"]:::code
    carrier["carrier"]:::code
    seller["seller"]:::code
    route["route"]:::code
    similar["similar cases<br/>(structured memory)"]:::code
    plan["plan<br/>plan.strong proposes 2–3 options"]:::model
    policy["policy_check<br/>price, limits, guardrails"]:::code
    human["await_human<br/>interrupt()"]:::person
    escalate["escalate<br/>on timeout"]:::code
    execute["execute<br/>check again, then act with idempotency keys"]:::code
    verify["verify<br/>final state; note.fast writes the note"]:::model
    triage --> carrier & seller & route & similar
    carrier & seller & route & similar --> plan --> policy --> human
    human -->|"timeout"| escalate --> human
    human -->|"approve or edit"| execute --> verify
    triage -->|"false alarm"| close["close"]:::code
    policy -->|"nothing allowed"| close
```

Blue nodes are code, orange nodes call a model, and green is a person. The note's model is
optional: if it fails, code writes a plainer note.

**Every action is checked three times:**
1. The planner's option, against the policy and the message guardrails.
2. The person's decision, in `agents.review`, which the API and the scenario suite both call.
3. The decided actions again, inside `execute`, before anything happens.

The scenario suite switches each layer off in turn to show what each one stops.

**The approval pause.** `await_human` calls LangGraph's `interrupt()`, and the run stops there,
checkpointed to PostgreSQL. A decision hours later, from another process, resumes it. Two rules
make resuming safe, and tests enforce both:
- **Nothing changes anything before `interrupt()` in a node.** On resume, LangGraph runs the
  paused node again from its first line.
- **Every side effect is idempotent.** Each action carries a key derived from the case and its
  position, and the simulated outside world performs a key once. A Hypothesis property test
  crashes the run at every point it draws and checks that each action happens exactly once.

**Running cases.** `Agent.drain` claims cases with
`UPDATE … WHERE id IN (SELECT … FOR UPDATE SKIP LOCKED)`, which also sets a lease. Two workers
never run the same case, and neither waits for the other. A worker that dies leaves a lease that
expires, and recovery resumes the graph from its last checkpoint. A decision is written with
`resume_with` and a lease in one transaction, so a crash between writing it and resuming the
graph is recovered too.

## The model path

Every call goes through `ModelGateway`, as architecture rule 21 requires. The gateway:

- maps a logical name (`plan.strong`, `note.fast`) to a provider model in `config/models.toml`;
- refuses the call **before** it is made if the day's provider-answered calls are spent;
- answers from a recording (a cassette) in replay mode, records in record mode, and calls the
  provider in live mode;
- writes one ledger row per call, with tokens, estimated cost, latency, prompt version, trace
  id, and whether a recording answered;
- opens a span with the generative-AI conventions, carrying counts and never prompts.

Text from carriers and customers reaches a model only inside a marked block, clipped to 500
characters and screened for instruction-like phrases. A match raises a flag and blocks nothing.
Nothing that spends money depends on the model obeying.

## Guests

A visitor's first request sets a signed, `HttpOnly`, `SameSite=Lax` cookie. Writes also carry an
`X-CSRF-Token` derived from the visitor id. There is no session table: the signature is the
proof. Guests share one world, so a decision is final for everyone. A visitor may start the agent
on 5 cases a day, and the service-wide model-call budget is the real limit
([ADR 8](adr/0008-guests-share-one-world.md)).

## The three parts to be able to draw

1. **The leakage guards.** Every source column is registered with its kind and the moment it
   becomes known. The as-of view is the reference definition of what was known at an instant,
   checked by Hypothesis properties. The fast feature builder must equal it, on random worlds
   and on the real data. The architecture checker refuses feature code that names a forbidden
   column. ([leakage audit](../ml/reports/leakage-audit.md),
   [postmortem 1](postmortems/0001-two-bugs-in-the-leakage-guard.md))
2. **The temporal splits.** Eight expanding-window development folds, each with an embargo as
   long as the label takes to become known, so no training label comes from after the fold's
   cut-off. Then a holdout scored once, month by month, each month by the model trained at its
   own cut-off. The selection rule was committed before the holdout existed.
   ([protocol](../ml/reports/protocol.md), [ADR 2](adr/0002-label-known-at-the-end-of-the-promised-day.md))
3. **The approval pause.** Interrupt, checkpoint, resume in another process, the two rules
   above, leases, and the third check at execution.
   ([ADR 5](adr/0005-a-checkpointed-graph-where-code-decides.md))

## Where it departs from the design

| Design said | Built | Why |
|---|---|---|
| A case opens when the risk crosses a threshold | A daily review list of the 50 riskiest open shipments, plus every missed promise and late handover | On the holdout the probabilities were no better than a constant, and the threshold rule lost money. The score ranks well, so it ranks the review list ([model card](../ml/reports/model-card.md)) |
| Case memory in pgvector | Structured similarity on trigger, lane, destination, category and risk, each match with its reasons | Explainable, needs no embedding model, and the cut line allowed it ([ADR 7](adr/0007-observability-budget-and-structured-case-memory.md)) |
| Each guest's decisions as a private overlay | One shared world; conflicts get a 409 | An overlay would mean forking the graph, effects and state per visitor ([ADR 8](adr/0008-guests-share-one-world.md)) |
| A Redis Streams adapter for the load test | Moved to version 1.1. The load test ran on PostgreSQL | The blueprint's cut line allows it ([load/README.md](../load/README.md)) |
| Weather among the investigation's sources | Route conditions from the data: the lane's recent delays and volume | No weather data matches 2018 Brazilian lanes without inventing it |
| A drift chart showing detection and recovery | A drift study that found the pre-set alarm rule fires almost every week | That is the measured result ([drift.md](../ml/reports/drift.md)) |
