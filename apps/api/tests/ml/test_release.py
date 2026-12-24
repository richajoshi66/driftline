import dataclasses
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from driftline.ml import release
from driftline.ml.artefact import Artefact
from driftline.ml.features import MISSING
from driftline.ml.models import Calibrated, Gbm, Logistic
from driftline.ml.release import ExportMismatchError, check, export, release_moment, verify
from driftline.ml.schema import Moment
from driftline.ml.train import Dataset, Fold, dataset, split
from tests.ml.test_features import random_world
from tests.ml.world import write_csvs

T = pd.Timestamp
FOLD = Fold(T("2018-04-01"), T("2018-05-01"))
CHOSEN = {
    "configuration": "logistic(C=0.1)/sigmoid",
    "candidate": "logistic",
    "params": {"C": 0.1},
    "calibration": "sigmoid",
}


def fitted(moment: Moment) -> tuple[Artefact, Calibrated, Dataset, Dataset]:
    data = dataset(random_world(7, size=400), moment)
    fit, calibrate, evaluate = split(data, FOLD)
    model = Calibrated(Logistic(moment, 0.1).fit(fit.features, fit.late), "sigmoid")
    model.fit(calibrate.features, calibrate.late)
    artefact = export(model, fit.features, moment, FOLD, (len(fit.late), len(calibrate.late)))
    return artefact, model, fit, evaluate


@pytest.fixture(scope="module", params=["ordered", "handed_to_carrier"])
def case(request: pytest.FixtureRequest) -> tuple[Artefact, Calibrated, Dataset, Dataset]:
    return fitted(request.param)


def test_the_export_reproduces_scikit_learn(
    case: tuple[Artefact, Calibrated, Dataset, Dataset],
) -> None:
    artefact, model, fit, evaluate = case

    assert verify(artefact, model, fit.features, evaluate.features) <= release.TOLERANCE
    assert artefact.version.endswith("@2018-04")
    assert artefact.cutoff == "2018-03-25"
    assert artefact.in_service_from == "2018-04-01"


def test_contributions_add_up_to_the_log_odds(
    case: tuple[Artefact, Calibrated, Dataset, Dataset],
) -> None:
    artefact, model, _, evaluate = case
    row = evaluate.features.iloc[0]
    features: dict[str, Any] = {
        str(k): (None if isinstance(v, float) and np.isnan(v) else v) for k, v in row.items()
    }

    explanation = artefact.explain(features)

    total = explanation.reference_logit + sum(c.contribution for c in explanation.contributions)
    assert total == pytest.approx(explanation.logit, abs=1e-12)
    assert explanation.probability == pytest.approx(
        model.predict(evaluate.features.iloc[:1])[0], abs=1e-12
    )
    sizes = [abs(c.contribution) for c in explanation.contributions]
    assert sizes == sorted(sizes, reverse=True)
    assert {c.feature for c in explanation.contributions} == set(artefact.feature_names)


def test_an_average_order_sits_at_the_reference() -> None:
    artefact, *_ = fitted("ordered")
    features: dict[str, object] = {n.name: n.mean for n in artefact.numeric}
    # Every numeric at its training mean; categories contribute their level minus the mean.
    explanation = artefact.explain({**features, **{c.name: MISSING for c in artefact.categorical}})

    numeric = {c.feature: c.contribution for c in explanation.contributions}
    for n in artefact.numeric:
        expected = (
            0.0 if n.missing is None else n.missing.weight * (0 - n.missing.mean) / n.missing.scale
        )
        assert numeric[n.name] == pytest.approx(expected, abs=1e-12)


def test_unseen_and_missing_values_are_scored_as_in_training(
    case: tuple[Artefact, Calibrated, Dataset, Dataset],
) -> None:
    artefact, model, _, evaluate = case
    frame = evaluate.features.iloc[:3].copy()
    frame["category"] = ["a category never seen", MISSING, MISSING]
    numeric = artefact.numeric[0].name
    frame[numeric] = np.nan

    assert artefact.predict(frame) == pytest.approx(model.predict(frame), abs=1e-12)
    none_row = {str(k): v for k, v in frame.iloc[1].items()} | {"category": None, numeric: None}
    assert artefact.explain(none_row).probability == pytest.approx(
        artefact.predict(frame.iloc[1:2])[0], abs=1e-12
    )


def test_the_json_round_trip_is_exact(
    case: tuple[Artefact, Calibrated, Dataset, Dataset],
) -> None:
    artefact, _, _, evaluate = case

    again = Artefact.from_json(json.loads(json.dumps(artefact.to_json())))

    assert again == artefact
    assert (again.predict(evaluate.features) == artefact.predict(evaluate.features)).all()
    with pytest.raises(ValueError, match="unsupported artefact format"):
        Artefact.from_json({**artefact.to_json(), "format": 99})


def test_a_tampered_export_is_refused(
    case: tuple[Artefact, Calibrated, Dataset, Dataset],
) -> None:
    artefact, model, _, evaluate = case
    tampered = dataclasses.replace(artefact, intercept=artefact.intercept + 0.01)

    with pytest.raises(ExportMismatchError, match="differs from scikit-learn"):
        verify(tampered, model, evaluate.features)


def test_only_a_logistic_model_with_sigmoid_calibration_is_exported() -> None:
    data = dataset(random_world(7, size=200), "ordered")
    fit, calibrate, _ = split(data, FOLD)
    model = Calibrated(Gbm("ordered", 0.1, 15, 20).fit(fit.features, fit.late), "isotonic")
    model.fit(calibrate.features, calibrate.late)

    with pytest.raises(TypeError, match="only a fitted logistic"):
        export(model, fit.features, "ordered", FOLD, (1, 1))
    with pytest.raises(TypeError, match="only logistic/sigmoid"):
        release_moment(data, {**CHOSEN, "calibration": "isotonic"}, (FOLD.start,))


def holdout_report() -> dict[str, Any]:
    headline = {
        "recall_at_budget": 0.4,
        "recall_at_budget_low": 0.3,
        "recall_at_budget_high": 0.5,
        "brier": 0.05,
        "calibration_error": 0.04,
    }
    moment = {
        "headline": {"chosen": headline, "lead_time": {**headline, "recall_at_budget": 0.3}},
        "failure_test": {"difference": 0.1, "low": 0.02, "high": 0.2, "failed": False},
    }
    return {"moments": {"ordered": moment, "handed_to_carrier": moment}}


@pytest.fixture(scope="module")
def released(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("release")
    write_csvs(random_world(7, size=400), root / "data")
    reports = root / "reports"
    reports.mkdir()
    selection = {"moments": {m: {"chosen": CHOSEN} for m in ("ordered", "handed_to_carrier")}}
    (reports / "selection.json").write_text(json.dumps(selection), encoding="utf-8")
    (reports / "holdout.json").write_text(json.dumps(holdout_report()), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(release, "MONTHS", (T("2018-03-01"), T("2018-04-01")))
        args = [
            "--data",
            str(root / "data"),
            "--reports",
            str(reports),
            "--out",
            str(root / "models"),
        ]
        assert release.main(args) == 0
    return root / "models"


def test_the_release_writes_every_month_and_a_manifest(released: Path) -> None:
    manifest = json.loads((released / "manifest.json").read_text(encoding="utf-8"))

    files = sorted(entry["file"] for entry in manifest["models"])
    assert files == [
        "handed_to_carrier/2018-03.json",
        "handed_to_carrier/2018-04.json",
        "ordered/2018-03.json",
        "ordered/2018-04.json",
    ]
    assert manifest["metrics"]["ordered"]["passes_protocol_test"] is True
    assert "CC BY-NC-SA 4.0" in manifest["licence"]
    artefact = Artefact.from_json(
        json.loads((released / "ordered" / "2018-04.json").read_text(encoding="utf-8"))
    )
    assert artefact.version == "ordered@2018-04"
    assert release.main(["--check", "--out", str(released)]) == 0


def test_check_finds_changed_missing_and_unlisted_artefacts(released: Path, tmp_path: Path) -> None:
    out = Path(shutil.copytree(released, tmp_path / "models"))
    changed = out / "ordered" / "2018-03.json"
    changed.write_text(changed.read_text(encoding="utf-8") + " ", encoding="utf-8")
    (out / "ordered" / "2018-04.json").unlink()
    (out / "ordered" / "2018-09.json").write_text("{}", encoding="utf-8")

    problems = check(out)

    assert "ordered/2018-03.json does not match its SHA-256 in the manifest" in problems
    assert "ordered/2018-04.json is in the manifest but missing" in problems
    assert "ordered/2018-09.json is not in the manifest" in problems
    assert release.main(["--check", "--out", str(out)]) == 1


def test_top_factors_are_the_largest_terms_of_each_row(
    case: tuple[Artefact, Calibrated, Dataset, Dataset],
) -> None:
    artefact, _, _, evaluate = case
    frame = evaluate.features.iloc[:5]

    tops = artefact.top_factors(frame, k=3)

    assert len(tops) == 5
    for i, top in enumerate(tops):
        row = {
            str(k): (None if isinstance(v, float) and np.isnan(v) else v)
            for k, v in frame.iloc[i].items()
        }
        full = artefact.explain(row).contributions
        assert [c.feature for c in top] == [c.feature for c in full[:3]]
        assert [c.contribution for c in top] == pytest.approx([c.contribution for c in full[:3]])
        json.dumps([c.value for c in top])  # values are plain JSON
