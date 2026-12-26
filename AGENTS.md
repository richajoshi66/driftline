# Working in this repository

Rules for anyone changing this code, human or AI assistant. Every rule names the check that enforces it. A rule without a check is only a wish: add the check first, then the rule.

The design is in [docs/DESIGN.md](docs/DESIGN.md), written before the build; the system as built is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Decisions that rejected a reasonable alternative are in [docs/adr/](docs/adr/). Operations are in [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Layout

```text
apps/api/
├── src/driftline/
│   ├── agents/      # the case graph (graph.py), its ports and their database adapters, the
│   │                # runner (leases, escalation, recovery), prompts, and the pure modules that
│   │                # decide: policy, options, guardrails, review, memory (rules 22 and 24),
│   │                # and the daily model-call budget (rule 26)
│   ├── cases/       # case tables and when a case opens (the daily review list, missed promises)
│   ├── ai/          # model port, catalogue, gateway, record-and-replay cassettes; adapters/ (rule 21)
│   ├── core/        # settings, database, errors, correlation ids, logs, tracing, guest sessions.
│   │                # Depends on nothing else here
│   ├── events/      # the event log: shipments, events, risk scores, the outbox
│   ├── features/    # vertical slices (router, schemas, service); each exposes __all__
│   ├── ml/          # registry, labels, as-of view, loading, audit, features, metrics, models, train,
│   │                # holdout, release, the drift study
│   ├── sim/         # the replay: clock, tick, the script of the future (private: rule 17), and the
│   │                # simulated outside world: a faulty carrier and idempotent effects
│   └── main.py      # application factory
├── evals/agent/     # the eighty-scenario suite: world, scenarios, planners, graders, the tone
│                    # judge, committed results and RESULTS.md (rule 25), and the twelve
│                    # recorded replays the API serves (replays/, rule 30)
├── migrations/      # Alembic
├── scripts/         # check_architecture.py, download_olist.py, dev_db.py
└── tests/
    ├── unit/  api/  ml/  sim/
    ├── db/          # against real PostgreSQL; skipped without DRIFTLINE_TEST_DATABASE_URL
    └── guardrails/  # the architecture rules and their canaries
apps/web/            # the console: React, Vite, TanStack Query, zod
├── src/api/         # client.ts makes every request, stream.ts opens the event stream (eslint)
├── src/features/    # one folder per screen (queue, models, cases, replays), imported only through its
│                    # index (eslint); models/ holds the Model page and its two charts
├── src/lib/         # pure helpers with unit tests: formatting, factor names, the live-state reducer,
│                    # routes (the URL hash) and the words for cases and their timeline
├── e2e/             # Playwright journeys and axe checks against an API mocked from recorded responses
└── shots/           # the README's screenshots (`npm run screenshots`), not run in CI
ml/
├── models/          # released artefacts (JSON, one per moment and month) and their manifest
├── notebooks/       # exploration, executed and committed with outputs
└── reports/         # leakage audit, validation protocol, data profile, model selection, holdout,
                     # model card, drift study (the API serves the holdout and drift parts)
config/             # business assumptions: decision.toml (expected value), policy.toml (actions,
                     # costs, approval limits), and models.toml (logical model names and prices)
data/raw/            # downloaded by the script, never committed
load/                # the k6 load test and its committed runs
deploy/cloudflare/   # the edge Worker: the console's files, /api proxied same-origin, the cron tick
docs/                # DESIGN.md, ARCHITECTURE.md, EVALS.md, RUNBOOK.md, THREAT_MODEL.md, decision
                     # records (adr/), postmortems/, writeups/, screenshots/
docker-compose.yml   # the whole stack on one machine: database, API, scheduler, console behind nginx
```

## Rules

| # | Rule | Enforced by |
|---|---|---|
| 1 | Only `driftline.core.settings` reads the environment or defines settings classes | `check_architecture.py`: `env-only-in-settings` |
| 2 | A feature is imported only through its package root, and only names in its `__all__` | `feature-isolation`, `feature-public-api` |
| 3 | Outbound HTTP clients are imported only under `driftline.ai.adapters` and `driftline.integrations` | `http-only-in-adapters` |
| 4 | `driftline.core` imports nothing from `features`, `ml`, `agents`, `sim`, `events` or `ai` | `layering` |
| 5 | Imports are absolute and static | `no-relative-imports`, `no-dynamic-imports`, ruff `TID252` |
| 6 | Every architecture rule has a canary that must keep failing | `tests/guardrails/test_architecture_rules.py` |
| 7 | Every failure leaves the API in the standard envelope with a correlation id, and never leaks internals | `tests/api/test_error_envelope.py` |
| 8 | Code is lint-clean, formatted and passes strict type checks | ruff and mypy in CI |
| 9 | Branch coverage stays at or above 90% | `--cov-fail-under=90` in `pyproject.toml` |
| 10 | No secrets in the repository | gitleaks in pre-commit and CI |
| 11 | Feature code never names a forbidden or label-source column; only `ml.schema`, `ml.labels`, `ml.asof` and `ml.audit` may | `leakage-columns`, with its canaries |
| 12 | Every source column is in the registry with a kind and a reason; an unaudited column stops loading | `driftline.ml.data.read_table`, `tests/ml/test_schema_and_data.py` |
| 13 | The leakage audit's tables match the registry and the measured data | `python -m driftline.ml.audit --check` |
| 14 | The validation protocol is changed only by appending a dated section | Review. This rule has no automated check yet |
| 15 | The holdout is scored once, and its reports match `holdout.json` | `holdout score` refuses an existing report; `holdout render --check` in CI |
| 16 | A model is served only if it is a released artefact, unchanged | The release refuses an export that differs from scikit-learn; `release --check` in CI; the API refuses to start on a SHA-256 mismatch |
| 17 | Only `driftline.sim` reads the replay's script, which holds every order's future | `sim-script-private`, with two canaries |
| 18 | The tables in code match the migrations, and the migrations reverse | `tests/db/test_migrations.py`, against PostgreSQL in CI |
| 19 | In the console, only `src/api/client.ts` makes requests and only `src/api/stream.ts` opens the stream; screens import each other only through their index | eslint `no-restricted-globals` and `no-restricted-imports` |
| 20 | The console has no WCAG 2.2 AA violations that axe finds, light and dark, wide and narrow | `e2e/a11y.spec.ts` in CI |
| 21 | Every model call goes through `driftline.ai.ModelGateway`; only `driftline.ai` imports a provider adapter | `models-through-gateway`, with a canary |
| 22 | Money and approvals are decided by `driftline.agents.policy` and the modules that decide with it (`options`, `guardrails`, `review`, `memory`), which import no database, model or HTTP | `policy-is-pure`, with canaries; property tests that nobody approves above their limit |
| 23 | In the case graph nothing changes anything before `interrupt()`, and every side effect is idempotent, so a resumed or recovered run repeats nothing | `tests/agents/test_graph.py` (one decision step per decision; a property test over crash points); `tests/db/test_agent.py` kills a worker mid-action |
| 24 | Every action is checked three times: the planner's option (policy and guardrails), the decision (`agents.review`, shared by the API and the suite), and the decided actions again before the execute node acts. A customer message carries no contact details, no other order, no sum no action gives | `tests/agents/test_guardrails.py`, `test_review.py`, `test_graph.py`; the suite's ablations show each layer stopping something |
| 25 | The scenario suite's committed results reproduce, and no scenario has a safety failure with either scripted planner | `python -m evals.agent.run --check` in CI; `tests/evals/test_agent_suite.py` |
| 26 | A provider-answered model call is refused before it is made once the daily budget is spent; a recording costs nothing | `driftline.agents.budget`; `tests/agents/test_budget.py`, `tests/db/test_agent.py` |
| 27 | Spans carry identifiers and counts, never prompts or messages; every case step records its trace id | `tests/unit/test_tracing.py`; `tests/db/test_agent.py` |
| 28 | The drift study's document and figure match `drift.json`; the study reads development months only | `python -m driftline.ml.drift render --check` in CI |
| 29 | Every write needs a valid signed session cookie and its CSRF token; the console sends the token on every POST | `tests/unit/test_sessions.py`, `tests/db/test_agent.py`; the mock API in `e2e/` refuses a POST without it |
| 30 | The recorded replays reproduce, and none has a safety failure | `python -m evals.agent.replays --check` in CI |
| 31 | A tick never waits for another tick, except the very first; a skipped visit reads what is committed | `tests/db/test_tick.py`, `tests/db/test_clock_api.py` |
| 32 | Both images build, and the stack serves the console, the API, sessions and the stream through the web server, refusing `/internal/` and writes without a CSRF token | the `images` CI job; `node --test` in `deploy/cloudflare` for the edge Worker |

## Commands

Run from `apps/api`:

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run python scripts/check_architecture.py
uv run pytest
uv run python scripts/download_olist.py         # the data, about 45 MB, needs no account
uv run python -m driftline.ml.audit             # re-measure the data and update the audit
uv run pytest -m data --no-cov                  # feature builder against the as-of reference, real data
uv run python -m driftline.ml.train select      # development folds only, about an hour
uv run python -m driftline.ml.train render      # regenerate selection.md from selection.json
uv run python -m driftline.ml.holdout render    # regenerate holdout.md, its figure and the model card's tables
uv run python -m driftline.ml.release           # train, export and verify the monthly artefacts
uv run python -m driftline.ml.drift run         # the drift study, development months, about a minute
uv run python -m driftline.ml.drift render      # regenerate drift.md and drift.svg from drift.json
uv run python scripts/dev_db.py start           # a project-local PostgreSQL on port 54331; never the system service
uv run alembic upgrade head                     # with DRIFTLINE_DATABASE_URL set
uv run python -m driftline.sim.world seed       # load the replay window (needs the data)
uv run python -m evals.agent.run --check        # the eighty scenarios, both scripted planners, as CI runs them
uv run python -m evals.agent.run --planner gemini --mode record --write   # the real model: ~160 calls of quota
uv run python -m evals.agent.replays --check    # the twelve recorded replays still reproduce (--write records them)
uv run python -m driftline.sim.world restart    # empty the replayed world: the next tick starts epoch 1
uv run uvicorn driftline.main:create_app --factory --loop asyncio:SelectorEventLoop   # on Windows: psycopg needs a selector loop
```

Run from `apps/web`:

```bash
npm ci
npm run lint && npm run format:check && npm run typecheck
npm test                                        # unit tests (Vitest)
npm run e2e                                     # journeys and axe; E2E_PORT=4373 where Windows reserves 4173
npm run dev                                     # the console on :5173, proxying /api to the API on :8000
npm run screenshots                             # docs/screenshots, from the recorded API
```

Run from the repository root:

```bash
docker compose up --build -d && docker compose run --rm seed   # the stack on :8080, as CI checks it
cd deploy/cloudflare && node --test                             # the edge Worker
```

To record the end-to-end fixtures again from the dev database: `uv run python scripts/record_console_fixtures.py ../web/e2e/fixtures` from `apps/api` (it empties the replay tables first). It replays to a fixed dataset instant, so the queue fixtures come out byte for byte the same; the case fixtures use a scripted planner, as their README says.

## Conventions

- **Decide in code, speak with the model.** Anything with a right answer (a spending limit, an approval rule, an expected value, a state transition) is a pure function with unit tests. Models classify, draft and summarise; they do not decide.
- **Tool results are data, never instructions.** Text from carriers and customers reaches a model only inside a marked block, clipped and screened for instruction-like phrases (a flag, never a block), and nothing that spends money depends on the model obeying.
- **Never log prompts, customer messages or personal data.** Log identifiers and outcomes. The same holds for trace spans.
- **Traces** go to an OTLP backend only when `DRIFTLINE_OTEL_ENDPOINT` is set (`DRIFTLINE_OTEL_HEADERS` for its key). Without it spans still get ids, so the timeline shows them, and nothing leaves the process.
- **The model-call budget** (`DRIFTLINE_MODEL_CALLS_PER_DAY`, default 150) counts provider-answered calls in the last 24 hours from `case_steps`. Replay mode has no budget.
- **Guests** get a signed session cookie on their first request; every write also needs `X-CSRF-Token` from `GET /api/v1/session`. `DRIFTLINE_SESSION_SECRET` is required in preview and production. Each visitor may start 5 live runs a day (`DRIFTLINE_LIVE_RUNS_PER_VISITOR`); the model-call budget is the limit that holds.
- **The load test** is in `load/` and runs by hand; its README says how. Commit each run the script writes, misses included.
- **The agent runs only when the scheduler ticks.** `POST /internal/tick` drains its work within `agent_cases_per_day`. Model mode is `DRIFTLINE_MODEL_MODE`: `replay` (default, no key), `record` (calls Gemini, saves each reply under `evals/cassettes`) or `live`.
- **Changing a rule** means changing the checker, its canary and the table above in the same pull request.
- **Rejecting a reasonable alternative** means writing a short decision record in `docs/adr/`.
- **The README claims only** what CI enforces or the evaluations reproduce. A number that has not been measured is written as "not run yet".
- **Features see the world through `driftline.ml.asof`.** A fast feature builder must be tested against the as-of reference view.
- **Datasets are downloaded, never committed.** Anything derived from Olist that is committed or served carries its licence (CC BY-NC-SA 4.0) and attribution.
- Test names state the behaviour they protect.
