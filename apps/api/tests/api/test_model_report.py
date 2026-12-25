"""The Model page's committed evaluation: served as committed, and required at start-up."""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from driftline.core.settings import Settings
from driftline.features.models import ReportError, load_report
from driftline.main import create_app
from driftline.ml import paths


def test_the_report_serves_the_holdout_calibration_and_the_drift_study_as_committed(
    client: TestClient,
) -> None:
    holdout = json.loads((paths.reports_dir() / "holdout.json").read_text(encoding="utf-8"))
    study = json.loads((paths.reports_dir() / "drift.json").read_text(encoding="utf-8"))

    body = client.get("/api/v1/models/report", params={"moment": "ordered"}).json()

    committed = holdout["moments"]["ordered"]
    assert body["calibration"]["chosen"] == committed["calibration_curves"]["chosen"]
    assert len(body["calibration"]["best_gbm"]) == 15
    assert body["holdout_months"] == committed["slices"]["month"]["chosen"]
    assert body["drift_weeks"] == study["moments"]["ordered"]["weeks"]
    assert body["alarm_rule"] == {
        "psi_above": 0.2,
        "ratio_band": [2 / 3, 3 / 2],
        "min_matured": 200,
    }
    assert body["drift_source"] == "ml/reports/drift.md"


def test_the_live_watch_needs_a_database(client: TestClient) -> None:
    assert client.get("/api/v1/models/drift").status_code == 503


def test_the_service_does_not_start_without_its_reports(tmp_path: Path) -> None:
    shutil.copy(paths.reports_dir() / "holdout.json", tmp_path / "holdout.json")
    with pytest.raises(ReportError, match=r"drift\.json"):
        load_report(tmp_path)
    with pytest.raises(ReportError):
        create_app(Settings(_env_file=None, env="test", reports_dir=tmp_path))
