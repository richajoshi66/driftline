"""Folds purge, embargo and split in time order; candidates fit and calibrate; the rule chooses."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from driftline.ml import train
from driftline.ml.data import load_raw
from driftline.ml.labels import labels
from driftline.ml.models import (
    AlwaysOnTime,
    Calibrated,
    Candidate,
    Gbm,
    LeadTime,
    Logistic,
    grid,
)
from driftline.ml.train import (
    CALIBRATION_SHARE,
    EMBARGO,
    Dataset,
    Fold,
    choose,
    dataset,
    evaluate_fold,
    select,
    split,
)
from tests.ml.test_features import random_world
from tests.ml.world import write_csvs

T = pd.Timestamp


@pytest.fixture(scope="module")
def data() -> Dataset:
    return dataset(random_world(5, size=400), "ordered")


FOLD = Fold(T("2018-03-01"), T("2018-04-01"))


def test_every_training_label_was_known_by_the_cut_off(data: Dataset) -> None:
    fit, calibrate, _ = split(data, FOLD)

    assert FOLD.cutoff == T("2018-03-01") - EMBARGO
    assert (fit.label_known_at <= FOLD.cutoff).all()
    assert (calibrate.label_known_at <= FOLD.cutoff).all()


def test_evaluation_covers_exactly_the_window_after_the_embargo(data: Dataset) -> None:
    _, _, evaluate = split(data, FOLD)

    assert len(evaluate.late) > 0
    assert (evaluate.moment_time >= FOLD.start).all()
    assert (evaluate.moment_time < FOLD.end).all()


def test_the_most_recent_share_of_training_calibrates(data: Dataset) -> None:
    fit, calibrate, _ = split(data, FOLD)

    assert fit.moment_time.max() <= calibrate.moment_time.min()
    share = len(calibrate.late) / (len(fit.late) + len(calibrate.late))
    assert share == pytest.approx(CALIBRATION_SHARE, abs=0.01)


def test_every_candidate_fits_and_every_calibrated_output_is_a_probability(data: Dataset) -> None:
    fit, calibrate, evaluate = split(data, FOLD)
    candidates: list[Candidate] = [
        AlwaysOnTime(),
        LeadTime(),
        Logistic("ordered", 1.0),
        Gbm("ordered", 0.1, 15, 5),
    ]
    for candidate in candidates:
        candidate.fit(fit.features, fit.late)
        for method in ("isotonic", "sigmoid", "none"):
            p = (
                Calibrated(candidate, method)
                .fit(calibrate.features, calibrate.late)
                .predict(evaluate.features)
            )
            if method != "none" or candidate.name != "lead_time":
                assert ((p >= 0) & (p <= 1)).all(), (candidate.name, method)


def test_a_category_unseen_in_training_is_treated_as_missing(data: Dataset) -> None:
    fit, _, evaluate = split(data, FOLD)
    model = Gbm("ordered", 0.1, 15, 5).fit(fit.features, fit.late)
    novel = evaluate.features.assign(customer_state="XX")

    assert model.encode(novel)["customer_state"].isna().all()
    assert np.isfinite(model.score(novel)).all()


def test_a_fold_yields_every_configuration_with_its_metrics(data: Dataset) -> None:
    rows = list(evaluate_fold(data, FOLD, [Logistic("ordered", 1.0)]))

    assert [r["configuration"] for r in rows] == [
        "always_on_time/none",
        "lead_time/isotonic",
        "logistic(C=1.0)/isotonic",
        "logistic(C=1.0)/sigmoid",
    ]
    assert all(r["fold"] == "2018-03" for r in rows)


def test_the_grid_is_the_protocols() -> None:
    names = [(c.name, tuple(c.params.values())) for c in grid("ordered")]

    assert len(names) == 10
    assert ("logistic", (0.1,)) in names
    assert ("gbm", (0.1, 31, 200)) in names


def test_the_rule_prefers_recall_then_breaks_near_ties_on_brier() -> None:
    def row(config: str, recall: float, brier: float) -> dict[str, object]:
        return {"configuration": config, "candidate": config.split("/")[0], "params": {},
                "calibration": "isotonic", "recall_at_budget": recall, "brier": brier}  # fmt: skip

    results = [
        row("lead_time/isotonic", 0.99, 0.01),  # a baseline is never chosen
        row("a/isotonic", 0.600, 0.060),
        row("b/isotonic", 0.597, 0.050),  # within half a point, better calibrated: chosen
        row("c/isotonic", 0.590, 0.040),  # too far behind on recall
    ]

    chosen = choose(results)

    assert chosen["configuration"] == "b/isotonic"
    assert chosen["contenders"] == ["a/isotonic", "b/isotonic"]


def test_labels_used_by_training_match_the_label_rules(data: Dataset) -> None:
    raw = random_world(5, size=400)
    table = labels(raw.orders).loc[data.features.index]

    assert list(data.late) == list(table["late"])


def test_selection_runs_every_fold_and_records_the_choice() -> None:
    raw = random_world(5, size=400)

    report = select(raw, ("ordered",), months=(T("2018-03-01"), T("2018-04-01")))

    entry = report["moments"]["ordered"]
    assert {r["fold"] for r in entry["folds"]} == {"2018-03", "2018-04"}
    assert len(entry["folds"]) == 2 * (2 + 2 * len(grid("ordered")))
    assert entry["chosen"]["configuration"] in entry["mean_by_configuration"]
    assert entry["chosen"]["candidate"] in {"logistic", "gbm"}


def test_the_command_writes_the_selection_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    write_csvs(random_world(5, size=400), data)
    monkeypatch.setattr(train, "DEVELOPMENT_MONTHS", (T("2018-04-01"),))
    monkeypatch.setattr(
        train, "select", lambda raw: select(raw, ("ordered",), months=(T("2018-04-01"),))
    )

    assert train.main(["select", "--data", str(data), "--reports", str(tmp_path)]) == 0

    report = json.loads((tmp_path / "selection.json").read_text(encoding="utf-8"))
    assert list(report["moments"]) == ["ordered"]
    markdown = (tmp_path / "selection.md").read_text(encoding="utf-8")
    assert report["moments"]["ordered"]["chosen"]["configuration"] in markdown


def test_render_rewrites_the_summary_from_the_json_without_fitting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    write_csvs(random_world(5, size=400), data)
    report = select(load_raw(data), ("ordered",), months=(T("2018-04-01"),))
    train.write(report, tmp_path)
    (tmp_path / "selection.md").unlink()

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("render must not fit anything")

    monkeypatch.setattr(train, "select", refuse)
    assert train.main(["render", "--reports", str(tmp_path)]) == 0
    assert (tmp_path / "selection.md").read_text(encoding="utf-8") == train.render_selection(report)


def test_choose_can_be_restricted_to_one_family() -> None:
    def result(name: str, candidate: str, recall: float, brier: float) -> dict[str, object]:
        return {
            "configuration": name,
            "candidate": candidate,
            "params": {},
            "calibration": "sigmoid",
            "recall_at_budget": recall,
            "brier": brier,
        }

    results = [
        result("logistic/sigmoid", "logistic", 0.50, 0.10),
        result("gbm-a/sigmoid", "gbm", 0.40, 0.09),
        result("gbm-b/isotonic", "gbm", 0.398, 0.08),
    ]

    assert choose(results)["configuration"] == "logistic/sigmoid"
    assert choose(results, family="gbm")["configuration"] == "gbm-b/isotonic"
