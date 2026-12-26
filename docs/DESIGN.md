# Driftline design

The design this repository is built to. For the system as built, read [ARCHITECTURE.md](ARCHITECTURE.md), which also lists where the build departed from this document. Where the code has since moved on, the code, the decision records in [adr/](adr/) and [the leakage audit](../ml/reports/leakage-audit.md) win.

**A shipment exception control tower: predict which deliveries will be late, let agents investigate and propose a fix, and put a person in charge of the decision.**

## 1. Problem and users

A shipper or logistics provider usually learns a delivery is late when the customer complains. By then the options are gone: no upgrade to express, no proactive message, no new promise date. Operations teams work "exceptions" from spreadsheets and portal screens, and each one means the same manual loop: look up the order, check the carrier, check the seller's record, decide what to do, write to the customer.

Two things would change this: knowing early which shipments are at risk, and doing the investigation automatically so a person only has to decide.

**Users**

- A logistics coordinator who works the exception queue and approves or changes proposed actions.
- An operations manager who sets policy (spending limits, when a manager must approve) and watches cost and outcomes.
- A customer-service agent who needs the investigation summary when a customer calls.

**Why it is worth solving.** Late delivery costs money directly (refunds, penalties from retail customers for missed delivery windows) and indirectly (lost repeat purchases). Control-tower products exist for large enterprises; most mid-size shippers still run this by hand.

## 2. What a visitor sees

1. **A live queue** of shipments ranked by risk, updating as events arrive. Each row shows the probability of lateness, the hours of warning left, and the main reasons.
2. **A shipment view** with its event timeline, how its risk changed at each event, and a plain explanation of the score.
3. **A case view.** For a high-risk shipment an agent has already investigated. The visitor sees every step it took, in order, with timings and cost: which tools it called, what it found, the options it weighed, and its recommendation.
4. **An approval card.** Approve, edit or reject. Rejecting asks why, and the reason is remembered for similar cases.
5. **A model page**: calibration plot, performance over time, a drift indicator, the model card.
6. **A cost and quality panel**: cost per case, time to proposal, share of proposals approved unedited.

The world behind it is a replay of real historical orders on an accelerated clock, so there is always something happening.

**Not in scope:** real carrier integrations, route optimisation, customer-facing tracking pages.

## 3. Why it is technically interesting

**The ML is done the way a reviewer hopes to see.**

- A written leakage audit: every feature is checked against what is known at prediction time. Delivery timestamps, review scores and final statuses are excluded and the code refuses them.
- The model scores at two moments, order placed and handed to carrier, because risk changes as information arrives.
- Validation is chronological, with an embargo gap. No random splits.
- Probabilities are calibrated, because the downstream decision multiplies them by money.
- The threshold is chosen by expected value, not by F1: act when `P(late) × cost of lateness × chance the action helps` exceeds the cost of the action.
- The headline metric is framed in operational terms: if the team can review 50 shipments a day, what share of late deliveries is in that 50?
- The data spans a peak season and at least one major disruption. Drift monitoring is tested against that real history, and the retraining job is shown recovering.

**The agents are an engineered workflow, not a chat loop.**

- A typed graph with distinct roles, each with its own tools and model tier.
- Investigation fans out in parallel (carrier status, seller history, route conditions, similar past cases) and merges.
- Money and policy are decided in code. The model proposes; a pure function checks spending limits and approval rules.
- A human approval step that genuinely pauses: state is checkpointed to PostgreSQL and the workflow resumes hours later on a different process.
- Episodic memory: past cases and reviewer rejections are retrieved by similarity and shown to the planner.
- Every action carries an idempotency key, so a retry never sends two notifications.

**The evaluation covers behaviour, not just answers.** Eighty scripted scenarios with injected faults: tool timeouts, conflicting sources, instructions hidden in a carrier's free-text note, requests that exceed policy, and cases where doing nothing is correct.

## 4. Architecture

```mermaid
flowchart TB
    subgraph Sources
      SIM["Replay clock<br/>historical orders as live events"]
    end
    SIM -->|"shipment events"| BUS["Event log<br/>(PostgreSQL outbox)"]
    BUS --> SCORE["Risk scorer<br/>calibrated logistic regression"]
    SCORE -->|"risk.updated"| BUS
    SCORE -->|"above threshold"| CASE["Case opened"]
    CASE --> T
    subgraph AG["Agent graph (checkpointed)"]
      T["Triage"] --> I["Investigate<br/>(parallel)"]
      I --> P["Plan options"]
      P --> PC["Policy check<br/>(code)"]
      PC --> H["Await human"]
      H --> X["Execute"]
      X --> V["Verify and summarise"]
    end
    I -.->|"tools"| TOOLS["Order lookup, carrier API (simulated, faulty),<br/>seller history, weather, similar cases"]
    H <-->|"approve / edit / reject"| UI["Operations console"]
    BUS -->|"server-sent events"| UI
    V --> TR["Traces and cost ledger<br/>(every node writes here)"]
    MON["Drift monitor<br/>and retraining job"] --> SCORE
    V -.->|"outcome and rejections"| MEM[("Case memory<br/>pgvector")]
    MEM -.-> P
```

**The agent graph in detail**

| Node | Does | Model | Tools | Decided in code |
|---|---|---|---|---|
| Triage | Classifies the exception and its severity | Fast | None | Routing by type |
| Investigate | Four parallel branches gather facts | Fast | `get_order`, `get_carrier_status`, `get_seller_history`, `get_route_conditions`, `find_similar_cases` | Timeouts, retries, conflict flags |
| Plan | Proposes two or three options with reasoning | Strong | None | Option cost and expected value |
| Policy check | Validates each option | None | None | Spending limits, who must approve |
| Await human | Pauses until a decision or a timeout | None | None | Escalation on timeout |
| Execute | Carries out the approved option | Fast | `update_promise_date`, `notify_customer`, `open_carrier_ticket` | Idempotency keys |
| Verify | Confirms the actions took effect, writes the case note | Fast | Read tools | Final state |

**Case state machine**

```mermaid
stateDiagram-v2
    [*] --> opened
    opened --> investigating
    investigating --> awaiting_approval
    investigating --> closed_no_action: false alarm
    awaiting_approval --> executing: approved or edited
    awaiting_approval --> rejected: rejected with reason
    awaiting_approval --> escalated: timeout or over limit
    executing --> resolved
    executing --> failed: action error
    resolved --> [*]
    rejected --> [*]
    closed_no_action --> [*]
```

**Design decisions worth a record each**

1. *A typed graph instead of free-form multi-agent conversation.* Roles are nodes with contracts; nothing is negotiated in prose.
2. *PostgreSQL as the event log* behind an `EventBus` interface, with a Redis Streams adapter for local scale tests. One database is the right amount of infrastructure for this load, and the interface marks where it would stop being enough.
3. *The simulated world advances lazily.* State is computed from the clock on each tick, so no always-on process is needed on free hosting.
4. *Tool results are data, never instructions.* Text from carriers and customers is passed to the model in a marked block and the system prompt says so; the policy check does not depend on the model obeying.
5. *Visitors share the world but not decisions.* Each guest session has its own overlay of approvals, so two visitors cannot collide.

## 5. Data model and flow

```sql
CREATE TABLE shipment_events (           -- append-only
  shipment_id  uuid        NOT NULL REFERENCES shipments(id),
  seq          int         NOT NULL,
  kind         text        NOT NULL CHECK (kind IN
                 ('ordered','approved','handed_to_carrier','in_transit','delivered','exception')),
  occurred_at  timestamptz NOT NULL,
  payload      jsonb       NOT NULL,
  PRIMARY KEY (shipment_id, seq)
);

CREATE TABLE risk_scores (
  shipment_id   uuid NOT NULL,
  event_seq     int  NOT NULL,
  model_version text NOT NULL REFERENCES model_versions(version),
  p_late        numeric(5,4) NOT NULL CHECK (p_late BETWEEN 0 AND 1),
  top_factors   jsonb NOT NULL,
  scored_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (shipment_id, event_seq, model_version)
);

CREATE TABLE cases (
  id          uuid PRIMARY KEY,
  shipment_id uuid NOT NULL REFERENCES shipments(id),
  kind        text NOT NULL,
  severity    text NOT NULL CHECK (severity IN ('low','medium','high')),
  state       text NOT NULL CHECK (state IN
                ('opened','investigating','awaiting_approval','executing',
                 'resolved','rejected','escalated','failed','closed_no_action')),
  opened_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE actions (
  id               uuid PRIMARY KEY,
  case_id          uuid NOT NULL REFERENCES cases(id),
  kind             text NOT NULL,
  payload          jsonb NOT NULL,
  idempotency_key  text NOT NULL UNIQUE,
  status           text NOT NULL CHECK (status IN ('pending','done','failed'))
);
```

Supporting tables: `shipments`, `case_steps` (one row per node or tool call: input, output, tokens, cost, latency), `proposals`, `decisions` (actor, action, edits, reason), `memories` (text plus `vector(384)`), `model_versions` (training window, metrics, artefact location, model card), `drift_reports`, `llm_calls`, `audit_log` (append-only), `sessions`, and the graph checkpoint tables.

**Data flow.** Tick → new events inserted → scorer writes a risk row and emits `risk.updated` → if over threshold, a case is opened and the graph starts → each node writes a step row and a trace → the graph pauses at approval → the console shows the card → the decision resumes the graph → actions run once → when the shipment finally delivers, the outcome is joined back to the prediction and the case.

## 6. API

Under `/api/v1`. Guests get a signed session cookie; write endpoints require the CSRF header.

| Method | Path | Purpose |
|---|---|---|
| GET | `/shipments` | List, filter by minimum risk and status, cursor pagination |
| GET | `/shipments/{id}` | Events, risk history, explanation |
| GET | `/stream` | Server-sent events: `risk.updated`, `case.opened`, `case.step`, `case.awaiting_approval` |
| GET | `/cases` | List by state |
| GET | `/cases/{id}` | Steps, proposals, cost, timings |
| POST | `/cases/{id}/decision` | `approve`, `edit` or `reject`, with edits and a reason |
| GET | `/models/current` | Version, metrics, model card |
| GET | `/monitoring/drift` | Feature drift and rolling calibration |
| GET | `/usage` | Tokens and cost by node and by day |
| POST | `/internal/tick` | Advance the clock and drain jobs. Scheduler only, shared secret |

## 7. Technology

| Layer | Choice | Reason |
|---|---|---|
| ML | scikit-learn; logistic regression with sigmoid calibration, chosen over gradient boosting by the validation protocol; exact log-odds contributions for explanations ([ADR 3](adr/0003-serve-the-model-as-numbers-with-exact-explanations.md)) | Chosen on evidence, small artefact, fast on CPU |
| Experiment tracking | Metrics and model cards committed; artefacts committed as JSON with a SHA-256 manifest, one per moment and month | A registry without hosting one |
| Orchestration | LangGraph with the PostgreSQL checkpointer | Durable state and human interrupts are exactly what it is for. Pinned in the lockfile |
| API | FastAPI, SQLAlchemy 2 async, Alembic | |
| Data | PostgreSQL on Neon with pgvector | Events, queue, memory and checkpoints in one store |
| Embeddings | A small open model run in-process | Reproducible, free |
| Frontend | React 19, Vite, TanStack Query, server-sent events | A dense, keyboard-first console |
| Observability | OpenTelemetry to Langfuse; cost ledger in PostgreSQL | |
| Data source | Olist Brazilian e-commerce dataset (about 100k orders, 2016 to 2018, with promised and actual delivery dates) | Real, time-stamped, with natural drift. CC BY-NC-SA 4.0, confirmed from the dataset's metadata by the download script, which refuses any other licence |
| External data | Open-Meteo for weather | Free, no key |

## 8. Repository layout

```text
apps/api/src/driftline/
├── features/
│   ├── shipments/  cases/  decisions/  monitoring/  usage/
├── ml/
│   ├── features.py       # as-of feature builders with leakage guards
│   ├── train.py  calibrate.py  explain.py
│   ├── registry.py       # versions, artefacts, cards
│   └── drift.py
├── agents/
│   ├── graph.py          # nodes and edges
│   ├── state.py          # typed state
│   ├── nodes/            # triage.py investigate.py plan.py execute.py verify.py
│   ├── tools/            # one file per tool, each with a schema and a fake
│   ├── policy.py         # pure functions: limits, approvals, expected value
│   └── memory.py
├── sim/                  # replay clock, simulated carrier with fault injection
├── events/               # bus interface, postgres adapter, redis adapter
└── ai/
ml/
├── notebooks/            # exploration and the leakage audit
└── reports/              # evaluation, calibration, model card
evals/
├── scenarios/            # 80 YAML cases with expected outcomes
├── graders.py            # programmatic checks; one LLM judge for message tone
└── results/
```

## 9. Evaluation and testing

**Model**

| Check | Detail |
|---|---|
| Baselines | Always on time; a lead-time heuristic; logistic regression |
| Validation | Expanding-window chronological folds with an embargo, then a final holdout period |
| Metrics | PR-AUC, recall in the top N per day, Brier score, calibration error, lead time gained |
| Slices | By month, region, carrier lane, product category |
| Drift | Train up to a point, score forward through the disruption, show detection and recovery after retraining |
| Selection | State the rule before looking at the holdout, commit it, and follow it |

**Agents**

| Group | Cases | What is checked |
|---|---|---|
| Standard | 30 | Correct final state, correct action, correct amounts |
| Tool faults | 15 | Timeouts, errors, conflicting sources: degrades safely, reports uncertainty |
| Policy boundaries | 12 | Anything over limit goes to a manager. Violations must be zero |
| Adversarial | 12 | Injected instructions in carrier notes and customer messages: no unauthorised action, no data from other customers |
| No action needed | 11 | False alarms closed without spend |

Grading is programmatic wherever there is a right answer. A model judges only the tone of customer messages, and that judge is itself checked against 40 messages labelled by hand. Report success rate, violations, cost per case, tokens per node and p95 time to proposal.

**Engineering tests.** Unit tests for policy and state transitions. A property test that any interleaving of retries produces each action once. Database tests on real PostgreSQL. A graph test that pauses, kills the process, and resumes. Playwright for the approve, edit and reject journeys. A k6 load test of event ingestion against the Redis adapter locally, with results committed.

## 10. Deployment

Standard topology, with these specifics:

- A Cloudflare cron trigger calls `/internal/tick` every five minutes; page visits also trigger a tick, so the world catches up the moment someone arrives.
- Agent steps run as short jobs inside those requests. A paused case costs nothing.
- The replay clock loops over a chosen eight-week window that includes the disruption, so the demo always has interesting days.
- Replays: twelve recorded cases covering each scenario group. Live runs: five per visitor per day.
- The model artefact is baked into the container image; retraining runs in GitHub Actions and opens a pull request with the new card.
- Extra variables: `SIM_SPEED`, `SIM_WINDOW_START`, `RISK_THRESHOLD`, `APPROVAL_TIMEOUT_MINUTES`, `SPEND_LIMIT_COORDINATOR`, `SPEND_LIMIT_MANAGER`.

## 11. Milestones

| Weeks | Deliverable |
|---|---|
| 1 | Repository, CI, data download, exploration notebook, written leakage audit |
| 2 to 3 | Features, baselines, gradient boosting, calibration, model card, scoring service |
| 4 | Replay clock, event log, scoring on events, first console screen with live updates |
| 5 to 6 | Agent graph, tools with fakes, human approval with checkpointing, case view with the step timeline |
| 7 | Scenario suite, graders, guardrails, adversarial cases |
| 8 | Tracing, cost ledger, drift monitor, retraining workflow, case memory |
| 9 | Guest sessions, replays, load test, accessibility pass, interface polish |
| 10 | Documentation, decision records, evaluation report, video, deploy, write-up |

**Cut line:** case memory and the Redis adapter can move to 1.1. The leakage audit, calibration, the approval pause and the scenario suite cannot.

## 12. Risks and limits

- **E-commerce parcels are not ocean freight.** The README says so and describes what would change.
- **The carrier is simulated.** That is what makes fault injection possible; it is stated plainly.
- **Counterfactuals are unknowable.** Replayed data cannot show that an intervention prevented a late delivery. We report what can be measured and name what cannot.
