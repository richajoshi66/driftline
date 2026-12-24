import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from driftline.core.settings import Settings
from driftline.features.models import RegistryError, load_registry
from driftline.main import create_app
from driftline.ml import paths


def test_the_current_model_is_the_latest_release_with_its_holdout_result(
    client: TestClient,
) -> None:
    manifest = json.loads((paths.models_dir() / "manifest.json").read_text(encoding="utf-8"))

    body = client.get("/api/v1/models/current").json()

    assert body["version"] == "handed_to_carrier@2018-08"
    assert body["configuration"] == "logistic(C=0.1)/sigmoid"
    assert body["holdout"] == manifest["metrics"]["handed_to_carrier"]
    assert body["holdout"]["passes_protocol_test"] is True
    assert body["model_card"] == "ml/reports/model-card.md"


def test_the_purchase_model_reports_that_it_failed_the_protocol_test(client: TestClient) -> None:
    body = client.get("/api/v1/models/current", params={"moment": "ordered"}).json()

    assert body["version"] == "ordered@2018-08"
    assert body["holdout"]["passes_protocol_test"] is False


@pytest.mark.parametrize(
    ("at", "version"),
    [
        ("2018-06-10T12:00:00", "handed_to_carrier@2018-06"),
        ("2018-06-01T00:00:00", "handed_to_carrier@2018-06"),
        ("2018-05-31T23:59:59", "handed_to_carrier@2018-05"),
        ("2017-09-01T00:00:00", "handed_to_carrier@2017-09"),
        ("2019-01-01T00:00:00", "handed_to_carrier@2018-08"),
    ],
)
def test_the_model_in_service_is_the_one_the_walk_forward_deployed_then(
    client: TestClient, at: str, version: str
) -> None:
    body = client.get("/api/v1/models/current", params={"at": at}).json()

    assert body["version"] == version
    assert body["in_service_from"] <= at[:10]
    assert body["cutoff"] < body["in_service_from"]


def test_before_the_first_release_no_model_was_in_service(client: TestClient) -> None:
    response = client.get("/api/v1/models/current", params={"at": "2017-08-31T23:00:00"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "no_model_in_service"


@pytest.mark.parametrize(
    "params",
    [{"at": "2018-06-10T12:00:00+00:00"}, {"at": "yesterday"}, {"moment": "delivered"}],
)
def test_bad_parameters_are_refused_in_the_envelope(
    client: TestClient, params: dict[str, str]
) -> None:
    response = client.get("/api/v1/models/current", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.fixture
def models_copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(paths.models_dir(), tmp_path / "models"))


def test_the_service_will_not_start_with_a_changed_artefact(models_copy: Path) -> None:
    artefact = models_copy / "ordered" / "2018-06.json"
    data = json.loads(artefact.read_text(encoding="utf-8"))
    data["intercept"] += 1.0
    artefact.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(RegistryError, match="does not match its SHA-256"):
        create_app(Settings(env="test", models_dir=models_copy, _env_file=None))


def test_missing_or_mislabelled_artefacts_are_refused(models_copy: Path, tmp_path: Path) -> None:
    with pytest.raises(RegistryError, match=r"no manifest\.json"):
        load_registry(tmp_path / "empty")

    manifest_path = models_copy / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["models"][0]["version"] = "ordered@1999-01"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RegistryError, match="not ordered@1999-01"):
        load_registry(models_copy)

    (models_copy / manifest["models"][0]["file"]).unlink()
    with pytest.raises(RegistryError, match="in the manifest but missing"):
        load_registry(models_copy)


def test_an_unknown_moment_is_reported_with_the_known_ones() -> None:
    registry = load_registry()

    with pytest.raises(Exception, match="no models for moment 'delivered'") as raised:
        registry.in_service("delivered", datetime(2018, 6, 1))
    assert getattr(raised.value, "extra", {}) == {"moments": ["handed_to_carrier", "ordered"]}


def test_the_clock_needs_a_database(client: TestClient) -> None:
    response = client.get("/api/v1/clock")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_not_configured"


@pytest.mark.parametrize("path", ["/api/v1/shipments", "/api/v1/stream"])
def test_the_queue_and_the_stream_need_a_database(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_not_configured"
