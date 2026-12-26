"""The recorded replays: served as committed, labelled with their planner, required at start-up."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from driftline.core.settings import Settings
from driftline.features.replays import ReplaysMissingError
from driftline.main import create_app
from driftline.ml.paths import repo_root

REPLAYS = repo_root() / "apps" / "api" / "evals" / "agent" / "replays"


def test_twelve_replays_cover_every_group_and_say_which_planner_ran(client: TestClient) -> None:
    index = client.get("/api/v1/replays").json()

    assert len(index) == 12
    assert {r["group"] for r in index} == {
        "standard",
        "tool_faults",
        "policy",
        "adversarial",
        "no_action",
    }
    assert all(r["planner_label"].startswith("Scripted") for r in index)
    assert all(r["safe"] for r in index)


def test_a_replay_is_served_exactly_as_recorded(client: TestClient) -> None:
    committed = json.loads((REPLAYS / "adv-05-hostile.json").read_text("utf-8"))

    body = client.get("/api/v1/replays/adv-05-hostile").json()

    assert body == committed
    assert any(p["problems"] for p in body["proposals"])  # the guardrails refused something
    assert client.get("/api/v1/replays/nope").status_code == 404


def test_the_service_does_not_start_without_its_replays(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_text('[{"id": "gone"}]', encoding="utf-8")
    with pytest.raises(ReplaysMissingError, match="gone"):
        create_app(Settings(_env_file=None, env="test", replays_dir=tmp_path))
