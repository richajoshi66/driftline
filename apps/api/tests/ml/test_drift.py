"""The drift study: its monitor's rules, a run on a small world, and its rendered files."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from driftline.ml import drift
from driftline.ml.train import Fold, dataset
from tests.ml.test_features import random_world
from tests.ml.test_holdout import selection_entry


def test_psi_is_zero_for_the_same_sample_and_grows_with_a_shift() -> None:
    rng = np.random.default_rng(0)
    reference = rng.uniform(0, 1, 5000)
    assert drift.psi(reference, reference) == pytest.approx(0, abs=1e-9)
    small = drift.psi(reference, np.clip(reference + 0.05, 0, 1))
    large = drift.psi(reference, np.clip(reference + 0.3, 0, 1))
    assert 0 < small < large
    with pytest.raises(ValueError, match="both samples"):
        drift.psi(reference, np.array([]))


@pytest.mark.parametrize(
    ("psi", "matured", "ratio", "reasons"),
    [
        (0.05, 500, 1.0, 0),
        (0.25, 500, 1.0, 1),
        (0.05, 500, 1.6, 1),
        (0.05, 500, 0.6, 1),
        (0.05, drift.MIN_MATURED - 1, 2.0, 0),
        (0.25, 500, 0.5, 2),
        (0.05, 500, None, 0),
    ],
)
def test_the_alarm_fires_on_score_drift_or_calibration_with_enough_labels(
    psi: float, matured: int, ratio: float | None, reasons: int
) -> None:
    assert len(drift.alarm(psi, matured, ratio)) == reasons


@pytest.fixture(scope="module")
def report() -> dict[str, Any]:
    data = dataset(random_world(5, size=400), "ordered")
    frozen = Fold(pd.Timestamp("2018-03-01"), pd.Timestamp("2018-05-01"))
    months = (pd.Timestamp("2018-03-01"), pd.Timestamp("2018-04-01"))
    result = drift.study(data, selection_entry()["chosen"], frozen, months)
    return {
        "study": "test",
        "psi_alarm": drift.PSI_ALARM,
        "ratio_band": list(drift.RATIO_BAND),
        "min_matured": drift.MIN_MATURED,
        "matured_window_days": 28,
        "moments": {"ordered": result},
    }


def test_the_study_scores_weeks_and_months_with_both_models(report: dict[str, Any]) -> None:
    result = report["moments"]["ordered"]
    assert [m["month"] for m in result["months"]] == ["2018-03", "2018-04"]
    assert result["frozen_cutoff"] == "2018-02-22"
    weeks = result["weeks"]
    assert weeks
    assert weeks[0]["week"] == "2018-03-05"
    assert all(pd.Timestamp(w["week"]).weekday() == 0 for w in weeks)
    for week in weeks:
        assert 0 <= week["frozen_mean_p"] <= 1
        assert 0 <= week["retrained_mean_p"] <= 1
        assert isinstance(week["alarm"], list)
    assert sum(m["orders"] for m in result["months"]) >= sum(w["orders"] for w in weeks)


def test_render_writes_and_checks_the_document_and_figure(
    report: dict[str, Any], tmp_path: Path
) -> None:
    (tmp_path / drift.REPORT).write_text(json.dumps(report), encoding="utf-8")
    assert drift.main(["render", "--check", "--reports", str(tmp_path)]) == 1
    assert drift.main(["render", "--reports", str(tmp_path)]) == 0
    assert drift.main(["render", "--check", "--reports", str(tmp_path)]) == 0
    document = (tmp_path / drift.DOCUMENT).read_text(encoding="utf-8")
    assert "Development months only" in document
    assert "## ordered" in document
    figure = (tmp_path / drift.FIGURE).read_text(encoding="utf-8")
    assert figure.startswith("<svg")
    assert "prefers-color-scheme: dark" in figure
    (tmp_path / drift.DOCUMENT).write_text(document + "edited", encoding="utf-8")
    assert drift.main(["render", "--check", "--reports", str(tmp_path)]) == 1
