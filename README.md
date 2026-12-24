# Driftline

A shipment exception control tower: predict which deliveries will be late, let agents investigate and propose a fix, and put a person in charge of the decision.

Work in progress.

## Measured so far

On the final holdout (May to August 2018, 23,920 orders scored at handover to the carrier, scored once), the risk model finds **44.6%** of late deliveries with 50 reviews a day, against **33.5%** for ranking by slack to the promised date. The 95% interval for the difference, from resampling days, is 0.026 to 0.168. **At purchase the model fails its pre-registered test**: 0.359 against 0.302, and the interval for the difference (−0.002 to 0.121) includes zero. Its probabilities are no better than a constant on Brier score, and the expected-value rule built on them **loses money** on the holdout, so the console ranks orders by the score and triggers nothing from it. Details and every caveat: [the model card](ml/reports/model-card.md).

## Where it stands

| Milestone | State |
|---|---|
| 1. Repository, CI, data download, exploration, leakage audit | Done |
| 2 to 3. Features, baselines, gradient boosting, calibration, model card, scoring service | Done |
| 4. Replay clock, event log, scoring on events, first console screen with live updates | Done: replay, event log, review queue, live stream, and the console's first screen |
| 5 to 6. Agent graph, tools with fakes, human approval with checkpointing, case view | Done: the case graph, the approval pause on PostgreSQL, the cases API, and the case screens |

Read first: [the leakage audit](ml/reports/leakage-audit.md), [the validation protocol](ml/reports/protocol.md) (fixed before any model was trained), [model selection on the development folds](ml/reports/selection.md), [the holdout](ml/reports/holdout.md), [the model card](ml/reports/model-card.md), [the exploration notebook](ml/notebooks/01_explore.ipynb), [the design](docs/DESIGN.md).

## The replay

The console shows a replay, not live traffic. The API loops 56 days of real orders (1 May to 26 June 2018, inside the holdout) at 60 times real speed, appends each purchase, approval, handover, missed promise and delivery to an event log in PostgreSQL, and scores purchases and handovers with the model that was in service at that instant. The features for each order are computed in advance by the same builder the evaluation used, so the replay shows what such a system would have shown; there is no live feature pipeline. [Decision record 4](docs/adr/0004-replay-real-orders-through-an-event-log.md) explains the choices.

## The agent

Each dataset midnight opens a case for each of the day's 50 highest-risk open shipments, the budget the model was evaluated on. A missed promise or a late handover opens one at once. An agent graph (LangGraph, checkpointed to PostgreSQL) investigates four sources in parallel, has a model propose two or three options, and stops for a person. Code prices every option and decides who may approve it; the model decides nothing. A person approves, edits or rejects, and the graph resumes, hours later or in another process, and carries out the approved actions under idempotency keys. [Decision record 5](docs/adr/0005-a-checkpointed-graph-where-code-decides.md) explains the choices.

What the tests enforce: no option above a role's limit can be approved, and an edit is checked like any option. A tool that times out or contradicts another is reported to the planner and the person. The property test crashes the run at every point Hypothesis draws, and each action still happens exactly once; a worker killed mid-action leaves the case for another worker, which finishes it without repeating anything.

What has not been run yet: any case with a real model. The console's recorded fixtures use a scripted planner, labelled in the fixtures and on screen. The free Gemini tier allows about 200 calls a day and no run has been recorded, so in a fresh checkout every case stops at the plan, marked blocked for replay mode. How often the planner's options are approved unedited, and what a case costs, are **not run yet**.

## The console

The first screen is the review queue: open shipments ranked by risk, each with the three factors that moved its score most, the dataset clock, and the model in service at each moment with its holdout result, pass or fail. It updates live from the event stream. The second is cases. Each case shows every step the agent took, with timings and estimated model cost, and the options it proposed with what the policy said about each. A card lets a person approve, edit or reject, acting as a coordinator or a manager; nobody signs in until milestone 9, and the API enforces each role's limit whatever the page shows. CI checks it with Playwright journeys and with axe for WCAG 2.2 AA, in light and dark, wide and narrow, against an API mocked from recorded responses. To run it against a local API: `npm run dev` in `apps/web`, with the API on port 8000.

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
