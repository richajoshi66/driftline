# Changelog

Notable changes to Driftline. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Added

- Repository scaffold.
- API foundation: validated settings, one error envelope with correlation ids, JSON logs, a health endpoint.
- Architecture rules checked from source, each with a canary that must keep failing, and a pull-request gate (lint, format, strict types, architecture, tests with a 90% branch-coverage floor, dependency audit, secret scan).
- Design document and the first decision record.
- Olist download script: licence check against the dataset's metadata, pinned version, SHA-256 verification, extraction of the expected file names only.
- Column registry (`driftline.ml.schema`): every source column with its kind (key, static, event, forbidden), when it becomes known, and why. The loader refuses files that differ from it and never reads the reviews.
- Label rules and scored populations for the two moments (`driftline.ml.labels`): late means not delivered by the end of the promised day, and every label is known at that moment.
- The as-of view (`driftline.ml.asof`): the reference definition of what was known at an instant, with Hypothesis property tests.
- Architecture rule `leakage-columns`, with two canaries.
- Exploration notebook, the leakage audit with tables generated from the registry and the measured data, and the validation protocol, fixed before any model was trained.
- Decision record 2 and the first postmortem.
- Features for both moments (`driftline.ml.features`): a fast builder on sorted event arrays, tested for equality against a slow reference written on the as-of view, on random worlds and on real orders (`pytest -m data`).
- Metrics (`driftline.ml.metrics`): recall and precision inside a daily review budget, Brier, log loss, expected calibration error, lead time, and a bootstrap over days.
- Candidates and calibration (`driftline.ml.models`), and selection on the eight development folds exactly as the protocol says (`python -m driftline.ml.train select`). The report is `ml/reports/selection.json`, with a generated summary in `selection.md`.
- The expected-value rule (`driftline.ml.decision`) and its business assumptions in `config/decision.toml`, fixed before the holdout.
- A dated addendum to the validation protocol, written before the holdout was scored: the decision assumptions, the third comparison (best gradient boosting), a secondary prior-shift variant (`prior_shift`) with its development-fold result and a written prediction, and how the holdout is reported.
- The holdout command (`python -m driftline.ml.holdout score`), committed before it ran: walk-forward monthly scoring, day-bootstrap intervals, the failure test against `lead_time`, slices, the never-delivered sensitivity, the expected-value rule with its sensitivity, and reliability diagrams. It refuses to score twice.
- The holdout, scored once: `ml/reports/holdout.json`, with `holdout.md`, the figure and the model card's tables generated from it and checked in CI. At purchase the chosen model fails the protocol's test; at handover it passes.
- The model card (`ml/reports/model-card.md`).
- Model release (`python -m driftline.ml.release`): the chosen model for each moment and month, trained as the walk-forward evaluation trained it, exported as JSON numbers, verified against scikit-learn, with a SHA-256 manifest checked in CI. Decision record 3.
- The scorer (`driftline.ml.artefact`) with exact per-feature contributions to the log-odds.
- `GET /api/v1/models/current?moment=&at=`: the model in service at an instant, with its holdout result. The API refuses to start if an artefact differs from its manifest.
- The replay (`driftline.sim`): a clock computed from the wall time and looped over a 56-day window of real orders, advanced lazily by visits and by `POST /internal/tick`. Each tick appends events to the PostgreSQL event log, scores purchases and handovers with the model in service at that instant, and writes outbox notifications. Decision record 4.
- Architecture rule `sim-script-private`: only the simulator reads the script that holds every order's future.
- `GET /api/v1/clock`; database tests against PostgreSQL in CI; Alembic migrations with a round-trip test; `scripts/dev_db.py`.
- `GET /api/v1/shipments`: the review queue of open shipments, late-by-rule first and then by risk, with each score's three largest factors, a minimum-risk filter and keyset pages.
- `GET /api/v1/stream`: server-sent events from the outbox, resumable with `Last-Event-ID`, with a `clock` frame on every poll.
- The console (`apps/web`): the review queue with the dataset clock, the model in service at each moment with its holdout verdict, each score's top factors in plain words, a minimum-risk filter, and live updates from the stream. Unit tests, Playwright journeys and axe checks (WCAG 2.2 AA, light and dark, wide and narrow) against an API mocked from recorded responses, in a new CI job.
- `scripts/record_console_fixtures.py`: records those responses from the real API on the dev database.
- The model layer (`driftline.ai`): a provider-neutral port, logical model names and published prices in `config/models.toml`, one gateway for every call with an estimated cost, the Gemini adapter, and record-and-replay cassettes so runs reproduce without a key.
- The policy check (`driftline.agents.policy`) and `config/policy.toml`: the actions the agent may propose, what each costs, the coordinator's and the manager's approval limits, and the escalation timeout. Pure functions, with property tests that nobody may approve above their limit.
- Architecture rules `models-through-gateway` and `policy-is-pure`, each with a canary.
- Cases (`driftline.cases`): each dataset midnight opens the day's review list (the 50 highest-risk open shipments without a case); a missed promise or a late handover opens one at once. Opened inside the tick, so a capped catch-up opens the same cases.
- The simulated outside world (`driftline.sim.outside`, `driftline.sim.carrier`): a carrier that reports only what has happened, with timeouts, errors and contradictions drawn deterministically from the order, and effects stored once per idempotency key.
- The case graph (`driftline.agents.graph`), on LangGraph with the PostgreSQL checkpointer: triage, four investigation branches in parallel with time limits, one retry and conflict flags, a plan from the strong model, the policy check, a pause for a person, execution with idempotency keys, verification and a closing note. Decision record 5.
- The runner (`driftline.agents.runner`): leases claimed with `SKIP LOCKED`, escalation to a manager after four dataset hours, recovery from dead workers, blocked cases retried when the model mode changes, and a daily case budget. The scheduler's tick drains it.
- `GET /api/v1/cases`, `GET /api/v1/cases/{id}` (the timeline, options, decisions, actions, effects and estimated model cost) and `POST /api/v1/cases/{id}/decision` (approve, edit or reject, checked again against the policy and the role).
- Rule 23, with a property test over crash points and a database test that kills a worker mid-action.
- The case screens in the console. Cases lists those waiting for a decision, those open, and all of them. A case shows its facts, the step timeline grouped by stage with timings and model cost, the options the agent proposed with what the policy said about each, and an approval card: choose a role, then approve, edit (change the message, the days, the voucher, or remove or add an action) or reject with a reason. It says when the agent is blocked or the budget has not reached a case. Playwright journeys and axe checks, light and dark, wide and narrow.
- The fixture recorder replays to a fixed dataset instant and records the case screens, with a scripted planner, labelled as such.

- The agent's scenario suite (`apps/api/evals/agent`): eighty scripted cases in the blueprint's five groups (standard, tool faults, policy boundaries, adversarial, no action), run through the real graph, policy and review in memory, graded in code. A reference planner shows every scenario can be passed; a hostile planner with a permissive reviewer shows that nothing out of policy, above a limit or leaking takes effect. Ablations switch off one layer at a time to show what each stops. CI re-runs both and fails on any change or any safety failure. The real-model run is built and not run yet.
- Message guardrails: a customer message may carry no contact details, no other order's id, no sum no action gives and no refund.
- A detector for instruction-like text in tool answers (English and Portuguese). It raises a flag for the planner and the reviewer and blocks nothing. Free text from outside is clipped to 500 characters.
- A third check: the execute node re-checks the decided actions against the policy and the decider's limit before doing anything, and fails the case if they do not pass.
- A tone judge (`judge.fast`) with forty labelled messages. It refuses to publish an agreement figure until the labels have been reviewed by hand. Not run yet.
- Decision record 6.
- Tracing with OpenTelemetry: a span per agent run, graph node, tool attempt and model call, the model spans with the generative-AI conventions (`gen_ai.*`), FastAPI's request span tagged with the correlation id. Spans carry no prompts. They are exported over OTLP only when `DRIFTLINE_OTEL_ENDPOINT` is set.
- The cost ledger: each case step records its prompt version, its trace id and whether a recording or a provider answered (migration 0003).
- A daily model-call budget (`DRIFTLINE_MODEL_CALLS_PER_DAY`, 150), counted from the ledger and enforced before the call. A case it stops is blocked as `budget` and resumes when the window has room; nothing new starts while it is spent.
- Case memory by structured similarity (`driftline.agents.memory`): trigger, lane, destination, category and risk score, each match with its reasons. Decision record 7.
- `GET /api/v1/cases/metrics` (cost per case, time to proposal, the share approved unedited, provider calls in 24 hours), `GET /api/v1/models/report` (the committed holdout and drift study) and `GET /api/v1/models/drift` (a live watch on the replay with the studied alarm rule).
- The drift study (`python -m driftline.ml.drift run`, development months only), `ml/reports/drift.md` and its figure, checked in CI.
- The console's Model page (calibration, month by month, the drift study, the live watch), a cost and quality panel on Cases, and the trace id, prompt version and source of each step in the timeline.
- A monthly retraining workflow (`.github/workflows/retrain.yml`) that re-runs the release and the drift study and opens a pull request when anything changed.
- Guest sessions (`driftline.core.sessions`): a signed `HttpOnly`, `SameSite=Lax` cookie naming a random visitor id, and an `X-CSRF-Token` header derived from it for every write. No session table. `GET /api/v1/session` returns the token and the visitor's live runs left. `DRIFTLINE_SESSION_SECRET` is required in preview and production (migration 0004). Decision record 8.
- `POST /api/v1/cases/{id}/run`: a visitor starts the agent on a case it has not reached, 5 times a day (`DRIFTLINE_LIVE_RUNS_PER_VISITOR`), under the service's model-call budget. Each decision records the visitor who made it.
- Twelve recorded replays of the scenario suite (`python -m evals.agent.replays`), served by `GET /api/v1/replays`, with each grade's reason. CI checks they still reproduce and have no safety failure.
- The console: a Replays page and a replay view (grades, options with what the policy refused, the outcome, every step), a "Run the agent now" panel on unstarted cases, the guest and their runs left in the header, and the CSRF token on every write, fetched again once if it is refused.
- A k6 load test of ingestion, alone and under about 50 visitors (`load/`), with three committed runs. The Redis Streams adapter moved to version 1.1, so it ran against PostgreSQL.
- `python -m driftline.sim.world restart` empties the replayed world and stops the clock.
- `npm run screenshots` writes the README's pictures to `docs/screenshots`.
- Container images for the API (built from the repository root, mirroring its layout, so it carries the released models, reports, policy and replays) and the console (nginx forwarding `/api`, the stream unbuffered, `/internal/` refused), and `docker-compose.yml` with a seed job and a five-minute scheduler. A new CI job builds both and checks the stack end to end.
- The edge Worker (`deploy/cloudflare`): the console's files, `/api` proxied under the same origin, security headers, and the cron tick, with tests. A manual deploy workflow for Cloud Run and Cloudflare using Workload Identity Federation. Not deployed. Decision record 9.
- A provider's PostgreSQL URL is accepted as printed (`sslmode`, `channel_binding`), and both drivers get the TLS requirement.
- Documents: the architecture as built, the evaluation report, the runbook (deploy, rollback, rotating each secret, symptoms), the threat model, two write-up drafts and a video script.

### Changed

- The decision endpoint's checks moved into `driftline.agents.review`, a pure function the scenario suite calls too, so simulated and real reviewers meet the same rules.
- The agent takes new cases newest first, then the most severe. Most severe first let cases days old jump ahead, and each was planned from the facts as they were when it opened.
- The note code writes when the note model cannot names each action in words.
- The secret scan skips one thing: a 64-hex `key` or `idempotency_key` line in a recorded console fixture. These are sha256 idempotency keys that the generic-api-key rule flagged on entropy. Every other rule and path is still scanned, and canaries confirmed a fake key in the same folder is still caught.

### Fixed

- Ticks queued behind the advisory lock. While one long tick ran, each visitor read of the queue or the clock started its own tick and waited for the lock while holding a pooled connection, until no request could get a connection. A tick now tries the lock and returns at once if another holds it (`busy: true` for the scheduler), and scoring runs off the event loop. Found by the load test: before the fix, 86% of ticks and 32% of visitor requests failed at 14,400×. After it, none failed. Postmortem 2.
- The live drift watch first counted an order once it was delivered or its promise had passed. Early deliveries are known within days and late ones only weeks later, so a recent window held mostly on-time orders and showed the model over-predicting thirty-fold. It now counts an order only once its promised day has ended, which selects on the promise, not the outcome. Caught on the recorded fixtures, before merge.

- The replay scored orders that have no item rows, and the model put them at 0.998, at the top of the queue. Their missing items record that they were never fulfilled, which no live system knows at checkout, so the replay leaves them out. The evaluation never scored them.
- `global_throughput_7d` counted handovers recorded before their own purchase, so features could see orders not yet placed. Found by the equivalence test on real data; written up in the postmortem.
