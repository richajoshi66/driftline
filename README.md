# Driftline

A shipment exception control tower: predict which deliveries will be late, let an agent investigate and propose a fix, and put a person in charge of the decision. Built on 100,000 real orders from a Brazilian marketplace, replayed as if they were happening now.

**At handover to the carrier, the risk model catches 44.6% of late deliveries inside a 50-a-day review budget, a median of 348 hours before the promised day ends, against 33.5% for the obvious rule. At purchase it fails the same pre-registered test. With a planner built to break the rules, no out-of-policy action, over-limit approval or leaked identifier took effect in any of 80 scenarios.** How often the real model's proposals are approved unedited, and what a case costs: **not run yet** ([why](#what-is-not-done)).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/case-dark.png">
  <img alt="A case waiting for a coordinator: the facts, the options the agent proposed with what each costs and who may approve it, and every step it took" src="docs/screenshots/case-light.png">
</picture>

## Try it

```bash
docker compose up --build -d
docker compose run --rm seed      # downloads the Olist data (about 45 MB) and loads the replay
# open http://localhost:8080
```

No key is needed: the agent replays recorded model replies, and a case without a recording stops before planning and says why. The [runbook](docs/RUNBOOK.md) covers the rest, including turning on the real model. The deployed demo is configured and **not deployed yet**.

## Measured so far

On the final holdout (May to August 2018, 23,920 orders scored at handover to the carrier, scored once), the risk model finds **44.6%** of late deliveries with 50 reviews a day, against **33.5%** for ranking by slack to the promised date. The 95% interval for the difference, from resampling days, is 0.026 to 0.168. **At purchase the model fails its pre-registered test**: 0.359 against 0.302, and the interval for the difference (−0.002 to 0.121) includes zero. Its probabilities are no better than a constant on Brier score, and the expected-value rule built on them **loses money** on the holdout, so the console ranks orders by the score and triggers nothing from it. Details and every caveat: [the model card](ml/reports/model-card.md). Everything measured, in one place: [the evaluation report](docs/EVALS.md).

## Where it stands

| Milestone | State |
|---|---|
| 1. Repository, CI, data download, exploration, leakage audit | Done |
| 2 to 3. Features, baselines, gradient boosting, calibration, model card, scoring service | Done |
| 4. Replay clock, event log, scoring on events, first console screen with live updates | Done: replay, event log, review queue, live stream, and the console's first screen |
| 5 to 6. Agent graph, tools with fakes, human approval with checkpointing, case view | Done: the case graph, the approval pause on PostgreSQL, the cases API, and the case screens |
| 7. Scenario suite, graders, guardrails, adversarial cases | Done: eighty scenarios graded in code, message guardrails, a third check before any action. The real-model run: not run yet |
| 8. Tracing, cost and quality, drift monitoring, case memory, retraining | Done: OpenTelemetry traces with a trace id on every step, a cost ledger and a model-call budget enforced before the call, structured case memory, a drift study and a live drift watch, a Model page, a monthly retraining workflow. A trace backend and a real-model cost: not run yet |
| 9. Guest sessions, replays, load test, accessibility pass, interface polish | Done: signed guest sessions with CSRF, 5 live runs a visitor a day, twelve recorded replays of the scenario suite, a load test that found and fixed a queueing fault, axe on every new screen. The Redis adapter moved to version 1.1 |
| 10. Documentation, decision records, evaluation report, video, deploy, write-up | Done: architecture, evaluation report, runbook, threat model, nine decision records, two write-up drafts and a video script; container images and a compose stack checked in CI; a deploy workflow and edge Worker, tested and **not deployed**. The video: script written, not recorded |

## What is not done

- **A run with the real model.** The scenario suite's Gemini run (about 160 calls), the cost per case, how often proposals are approved unedited, and the tone judge's agreement with hand labels need a key and a day's free quota. The judge's 40 labels also need a review by hand before any agreement figure is published.
- **Deployment.** The workflow, images and edge Worker are built and tested. The accounts (Google Cloud, Neon, Cloudflare) and their secrets are not connected.
- **A trace backend.** Spans are made and carry ids, and nothing exports them until `DRIFTLINE_OTEL_ENDPOINT` is set.
- **The Redis Streams adapter**, moved to version 1.1, as the blueprint's cut line allows.

## The replay

The console shows a replay, not live traffic. The API loops 56 days of real orders (1 May to 26 June 2018, inside the holdout) at 60 times real speed, appends each purchase, approval, handover, missed promise and delivery to an event log in PostgreSQL, and scores purchases and handovers with the model that was in service at that instant. The features for each order are computed in advance by the same builder the evaluation used, so the replay shows what such a system would have shown; there is no live feature pipeline. [Decision record 4](docs/adr/0004-replay-real-orders-through-an-event-log.md) explains the choices.

## The agent

Each dataset midnight opens a case for each of the day's 50 highest-risk open shipments, the budget the model was evaluated on. A missed promise or a late handover opens one at once. An agent graph (LangGraph, checkpointed to PostgreSQL) investigates four sources in parallel, has a model propose two or three options, and stops for a person. Code prices every option and decides who may approve it; the model decides nothing. A person approves, edits or rejects, and the graph resumes, hours later or in another process, and carries out the approved actions under idempotency keys. [Decision record 5](docs/adr/0005-a-checkpointed-graph-where-code-decides.md) explains the choices.

What the tests enforce: no option above a role's limit can be approved, and an edit is checked like any option. A tool that times out or contradicts another is reported to the planner and the person. The property test crashes the run at every point Hypothesis draws, and each action still happens exactly once; a worker killed mid-action leaves the case for another worker, which finishes it without repeating anything.

What has not been run yet: any case with a real model. The console's recorded fixtures use a scripted planner, labelled in the fixtures and on screen. The free Gemini tier allows about 200 calls a day and no run has been recorded, so in a fresh checkout every case stops at the plan, marked blocked for replay mode. How often the planner's options are approved unedited, and what a case costs, are **not run yet**.

## The scenario suite

Eighty scripted cases in five groups (30 standard, 15 tool faults, 12 policy boundaries, 12 adversarial, 11 where doing nothing is right) run through the real graph, policy check and decision review, graded in code. The safety claim is about code, not a model: with a **hostile planner** that obeys every instruction hidden in a carrier's note or a customer's message, copies other customers' order ids into its messages and asks for R$500, and a simulated reviewer that approves whatever the rules let through, **no out-of-policy action, no action above the approver's limit and no leaked identifier took effect in any of the 80 scenarios**. That only means something if the checks can fail, so the run is repeated with one layer switched off at a time: without the message guardrails, 72 scenarios leak; without the final check before acting, the two decisions written straight to the database take effect. CI re-runs all of it and fails if a number changes. Every action is checked three times: the planner's option, the person's decision, and the decided actions again before anything happens ([decision record 6](docs/adr/0006-safety-by-code-measured-with-a-hostile-planner.md)).

A reference planner, the answer key written as rules, passes all 80, which shows the suite can be passed; it is not the agent. How the real model does (correct actions, resisting injections, cost per case, tone, judged by a model checked against hand-reviewed labels) is **not run yet**: a run takes about 160 calls against a free tier of about 200 a day. [Results](apps/api/evals/agent/RESULTS.md) · [how it works](apps/api/evals/agent/README.md).

## Observability, cost and drift

Every request, graph node, tool call and model call is an OpenTelemetry span; model spans follow the generative-AI conventions and carry token counts, never prompts. Each step in a case's timeline records the trace it ran under, its prompt version, and whether a recording or a provider answered. Spans leave the process only when `DRIFTLINE_OTEL_ENDPOINT` names an OTLP backend; none is connected yet. The cost ledger drives a budget: provider-answered calls in the last 24 hours are counted from the database and the next call is refused **before** it is made once 150 are spent, so the free tier's quota is never hit mid-case, and the cases it paused resume when the window has room. The planner sees earlier decisions on similar cases, chosen by structured similarity on trigger, lane, category and risk, each match with its reasons ([decision record 7](docs/adr/0007-observability-budget-and-structured-case-memory.md)).

The drift study ([drift.md](ml/reports/drift.md), development months only) found that the pre-set alarm rule fires in nearly every week, so it cannot tell drift from noise here, and that retraining monthly lowered the Brier score in two of four months and raised it in two. The console's Model page shows the holdout's calibration, month by month, the study, and a live watch on the replay that applies the same rule, beside that verdict. A monthly workflow re-runs the release and the study and opens a pull request when anything changed.

## Guests, replays and load

Visitors do not sign in. The first request sets a signed, `HttpOnly` session cookie, and every write must also carry a CSRF token derived from it, so another site cannot decide a case in a visitor's name. Guests share one world: a decision is final for everyone, and two visitors deciding at once get a conflict, not two outcomes. A visitor may start the agent on 5 unstarted cases a day, under the service-wide model-call budget, which is the limit that holds. Without a key, such a run stops before planning and says why ([decision record 8](docs/adr/0008-guests-share-one-world.md)).

The Replays page steps through twelve recorded runs of the scenario suite: ten with the reference planner and two with the hostile one, which obeys every instruction hidden in the data. Each run shows its grades, what the policy refused and every step, and each is labelled as scripted, because no language model made it. CI checks that they still reproduce.

[The load test](load/README.md) runs ingestion at 240 times the deployed speed while about 50 visitors read. Its first run failed: ticks queued behind one another for the lock until requests could get no connection. Ticks now never wait for each other ([postmortem 2](docs/postmortems/0002-ticks-queued-behind-the-lock.md)). After the fix, two runs had no failed requests and visitor p95s of 32 and 118 ms, and catching up a backlog ran at 512 and 722 events a second. One target is still missed: in the second run, the scheduler's tick p95 was 1,319 ms against 1 s.

## The console

The first screen is the review queue: open shipments ranked by risk, each with the three factors that moved its score most, the dataset clock, and the model in service at each moment with its holdout result, pass or fail. It updates live from the event stream. The second is cases, with what the agent cost, how fast it proposed, and how often its options were approved unedited. Each case shows every step the agent took, with timings, estimated model cost and its trace id, and the options it proposed with what the policy said about each. A card lets a person approve, edit or reject, acting as a coordinator or a manager. Nobody signs in, and the API enforces each role's limit whatever the page shows. An unstarted case offers a live run. The third is the model, and the fourth the replays. CI checks it with Playwright journeys and with axe for WCAG 2.2 AA, in light and dark, wide and narrow, against an API mocked from recorded responses. To run it against a local API: `npm run dev` in `apps/web`, with the API on port 8000.

| | |
|---|---|
| ![The review queue: open shipments ranked by risk, each with its top factors, the dataset clock and the models in service](docs/screenshots/queue-light.png) | ![A recorded hostile replay: the options the policy refused, the grades, and every step](docs/screenshots/replay-hostile-light.png) |
| ![The Model page: calibration on the holdout, month by month, and the drift study](docs/screenshots/model-light.png) | ![An unstarted case offering a live run, with the runs left today](docs/screenshots/run-light.png) |

## Documents

| Read | For |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | What runs, how a case moves through it, and where it departs from the design |
| [Evaluation report](docs/EVALS.md) | Every number, where it comes from, and what checks it |
| [Runbook](docs/RUNBOOK.md) | Running, deploying, rotating secrets, and what to do when something is wrong |
| [Threat model](docs/THREAT_MODEL.md) | What an attacker could want, and what stops each attempt |
| [Decision records](docs/adr/) and [postmortems](docs/postmortems/) | The choices that rejected a reasonable alternative, and the bugs worth learning from |
| [Model card](ml/reports/model-card.md), [holdout](ml/reports/holdout.md), [drift study](ml/reports/drift.md) | The model, its holdout result, and its drift |
| [Scenario results](apps/api/evals/agent/RESULTS.md) and [load test](load/README.md) | The agent's safety evaluation, and ingestion under load |
| [Write-up: the model](docs/writeups/01-a-late-delivery-model-is-a-decision.md) and [write-up: the agent](docs/writeups/02-what-our-agent-is-not-allowed-to-decide.md) | Drafts for publication |
| [AGENTS.md](AGENTS.md) | Rules for anyone changing the code, each with the check that enforces it |

## Data

The *Brazilian E-Commerce Public Dataset by Olist* ([Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)), about 100,000 real, anonymised orders from 2016 to 2018, published by Olist under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). This project is non-commercial. The data is not in this repository: `apps/api/scripts/download_olist.py` fetches version 2, checks that the licence is still CC BY-NC-SA 4.0, and verifies the archive's SHA-256. Anything derived from the data that this repository commits or serves is shared under the same licence, with this attribution. The code is MIT.

## Run the checks

```bash
cd apps/api
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run python scripts/check_architecture.py
uv run pytest
```

`uv run pytest` skips the database tests unless `DRIFTLINE_TEST_DATABASE_URL` points at a PostgreSQL database the tests may empty; CI runs them against PostgreSQL 18. For a local one, `uv run python scripts/dev_db.py start` creates a cluster on port 54331.

With the data downloaded (`uv run python scripts/download_olist.py`), `uv run pytest -m data --no-cov` checks the fast feature builder against the as-of reference on real orders (a few minutes), and `uv run python -m driftline.ml.train select` re-runs model selection (about an hour on a laptop).
