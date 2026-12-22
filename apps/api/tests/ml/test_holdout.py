import json
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from driftline.ml import holdout
from driftline.ml.holdout import build, clean, slice_rows, walk_forward
from driftline.ml.metrics import Scored
from driftline.ml.models import Gbm, Logistic
from driftline.ml.train import dataset
from tests.ml.test_features import random_world
from tests.ml.world import write_csvs

T = pd.Timestamp
MONTHS = (T("2018-03-01"), T("2018-04-01"))
GBM = {"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 50}


def selection_entry() -> dict[str, Any]:
    return {
        "chosen": {
            "configuration": "logistic(C=0.1)/sigmoid",
            "candidate": "logistic",
            "params": {"C": 0.1},
            "calibration": "sigmoid",
        },
        "folds": [
            {
                "configuration": "gbm(...)/isotonic",
                "candidate": "gbm",
                "params": GBM,
                "calibration": "isotonic",
                "recall_at_budget": 0.3,
                "brier": 0.1,
            }
        ],
    }


def test_build_recreates_the_recorded_configuration() -> None:
    logistic = build({"candidate": "logistic", "params": {"C": 0.1}}, "ordered")
    gbm = build({"candidate": "gbm", "params": GBM}, "handed_to_carrier")

    assert isinstance(logistic, Logistic)
    assert logistic.c == 0.1
    assert isinstance(gbm, Gbm)
    assert dict(gbm.params) == GBM
    with pytest.raises(ValueError, match="unknown candidate"):
        build({"candidate": "forest", "params": {}}, "ordered")


def test_walk_forward_scores_each_month_with_its_own_models() -> None:
    data = dataset(random_world(5, size=400), "ordered")

    pooled, predictions, months, names = walk_forward(data, selection_entry(), MONTHS)

    assert [m["month"] for m in months] == ["2018-03", "2018-04"]
    assert months[0]["cutoff"] == "2018-02-22"
    assert sum(m["orders"] for m in months) == len(pooled.late)
    assert set(predictions) == set(holdout.SERIES)
    assert all(len(p) == len(pooled.late) for p in predictions.values())
    assert pooled.moment_time.min() >= T("2018-03-01")
    assert names["best_gbm"] == "gbm(...)/isotonic"
    assert not np.allclose(predictions["chosen"], predictions["chosen_prior_shift"])


def test_walk_forward_refuses_months_without_orders() -> None:
    data = dataset(random_world(5, size=100), "ordered")

    with pytest.raises(ValueError, match="no holdout orders"):
        walk_forward(data, selection_entry(), (T("2019-01-01"),))


def test_a_slice_is_measured_against_the_pooled_review_list() -> None:
    # One day, budget 50: the 50 highest of 60 orders are reviewed, whatever the slice.
    p = np.linspace(0.01, 0.6, 60)
    late = np.zeros(60)
    late[[0, 59]] = 1  # the lowest-scored and the highest-scored order are late
    s = Scored(late, p, np.zeros(60, dtype=np.int64), np.zeros(60))
    labels = pd.Series(["a"] * 30 + ["b"] * 30)

    rows = {r["slice"]: r for r in slice_rows(s, labels)}

    assert rows["a"]["recall_at_budget"] == 0.0  # order 0 is not in the top 50
    assert rows["b"]["recall_at_budget"] == 1.0
    assert rows["a"]["orders"] == 30
    assert rows["a"]["late_rate"] == pytest.approx(1 / 30)


def test_clean_turns_non_finite_numbers_into_null() -> None:
    cleaned = clean({"a": [1.0, math.nan], "b": (math.inf, "x"), "c": {"d": -math.inf}})

    assert cleaned == {"a": [1.0, None], "b": [None, "x"], "c": {"d": None}}


@pytest.fixture(scope="module")
def scored_reports(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Score a small world once for the whole module; it takes most of a minute."""
    root = tmp_path_factory.mktemp("holdout")
    data = root / "data"
    write_csvs(random_world(5, size=400), data)
    reports = root / "reports"
    reports.mkdir()
    selection = {"moments": {m: selection_entry() for m in ("ordered", "handed_to_carrier")}}
    (reports / "selection.json").write_text(json.dumps(selection), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(holdout, "MONTHS", MONTHS)
        patch.setattr(holdout, "RESAMPLES", 20)
        assert holdout.main(["score", "--data", str(data), "--reports", str(reports)]) == 0
    return reports


@pytest.fixture
def scored_once(scored_reports: Path, tmp_path: Path) -> Path:
    """A private copy of the scored reports, so a test may change them."""
    return Path(shutil.copytree(scored_reports, tmp_path / "reports"))


def test_scoring_writes_the_report_the_document_and_the_figure(scored_once: Path) -> None:
    report = json.loads((scored_once / "holdout.json").read_text(encoding="utf-8"))

    assert report["assumptions"]["threshold"] == pytest.approx(0.25)
    for moment in ("ordered", "handed_to_carrier"):
        m = report["moments"][moment]
        assert set(m["headline"]) == set(holdout.SERIES)
        low, high = m["headline"]["chosen"]["brier_low"], m["headline"]["chosen"]["brier_high"]
        assert low <= m["headline"]["chosen"]["brier"] <= high
        assert m["failure_test"]["failed"] == (m["failure_test"]["low"] <= 0)
        assert len(m["decisions"]["chosen"]) == 7
        assert {"month", "region", "shipping", "category"} <= set(m["slices"])
    document = (scored_once / "holdout.md").read_text(encoding="utf-8")
    assert "Failure test" in document
    assert "logistic(C=0.1)/sigmoid" in document
    assert (scored_once / "holdout-calibration.svg").read_text(encoding="utf-8").startswith("<svg")


def test_the_holdout_is_scored_only_once(scored_once: Path) -> None:
    before = (scored_once / "holdout.json").read_text(encoding="utf-8")

    assert holdout.main(["score", "--reports", str(scored_once)]) == 2
    assert (scored_once / "holdout.json").read_text(encoding="utf-8") == before


def test_scoring_needs_a_committed_selection(tmp_path: Path) -> None:
    assert holdout.main(["score", "--reports", str(tmp_path)]) == 2
    assert not (tmp_path / "holdout.json").exists()


def test_render_check_catches_a_hand_edit(scored_once: Path) -> None:
    assert holdout.main(["render", "--check", "--reports", str(scored_once)]) == 0

    document = scored_once / "holdout.md"
    document.write_text(document.read_text(encoding="utf-8") + "edited\n", encoding="utf-8")
    assert holdout.main(["render", "--check", "--reports", str(scored_once)]) == 1

    assert holdout.main(["render", "--reports", str(scored_once)]) == 0
    assert holdout.main(["render", "--check", "--reports", str(scored_once)]) == 0


def test_the_model_card_tables_are_rendered_from_the_report(scored_once: Path) -> None:
    card = scored_once / "model-card.md"
    names = ("headline", "decision", "shift", "shipping")
    card.write_text(
        "# Card\n\n"
        + "".join(f"<!-- generated:{n} -->\nstale\n<!-- /generated:{n} -->\n\n" for n in names),
        encoding="utf-8",
    )

    assert holdout.main(["render", "--check", "--reports", str(scored_once)]) == 1
    assert holdout.main(["render", "--reports", str(scored_once)]) == 0

    text = card.read_text(encoding="utf-8")
    assert "stale" not in text
    assert "| `ordered` | chosen |" in text
    assert holdout.main(["render", "--check", "--reports", str(scored_once)]) == 0
