# Driftline

A shipment exception control tower: predict which deliveries will be late, let agents investigate and propose a fix, and put a person in charge of the decision.

Work in progress.

## Measured so far

On the final holdout (May to August 2018, 23,920 orders scored at handover to the carrier, scored once), the risk model finds **44.6%** of late deliveries with 50 reviews a day, against **33.5%** for ranking by slack to the promised date. The 95% interval for the difference, from resampling days, is 0.026 to 0.168. **At purchase the model fails its pre-registered test**: 0.359 against 0.302, and the interval for the difference (−0.002 to 0.121) includes zero. Its probabilities are no better than a constant on Brier score, and the expected-value rule built on them **loses money** on the holdout, so the console (not built yet) is designed to rank orders by the score, not to trigger actions from it. Details and every caveat: [the model card](ml/reports/model-card.md).

## Where it stands

| Milestone | State |
|---|---|
| 1. Repository, CI, data download, exploration, leakage audit | Done |
| 2 to 3. Features, baselines, gradient boosting, calibration, model card, scoring service | Holdout and model card in review; scoring service not started |

Read first: [the leakage audit](ml/reports/leakage-audit.md), [the validation protocol](ml/reports/protocol.md) (fixed before any model was trained), [model selection on the development folds](ml/reports/selection.md), [the holdout](ml/reports/holdout.md), [the model card](ml/reports/model-card.md), [the exploration notebook](ml/notebooks/01_explore.ipynb), [the design](docs/DESIGN.md).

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

With the data downloaded (`uv run python scripts/download_olist.py`), `uv run pytest -m data --no-cov` checks the fast feature builder against the as-of reference on real orders (a few minutes), and `uv run python -m driftline.ml.train select` re-runs model selection (about an hour on a laptop).
