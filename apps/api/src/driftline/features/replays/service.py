"""The recorded replays, loaded once at start-up from ``evals/agent/replays``.

They are files the scenario suite wrote and CI checks still reproduce
(``python -m evals.agent.replays --check``). The service serves them as they
are and never runs them, so visitors can step through twelve cases at no cost.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftline.core.errors import AppError

INDEX = "index.json"


class ReplayNotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ReplaysMissingError(RuntimeError):
    """The recorded replays are missing; the service does not start."""


@dataclass(frozen=True)
class Replays:
    index: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]

    def get(self, replay_id: str) -> dict[str, Any]:
        found = self.by_id.get(replay_id)
        if found is None:
            raise ReplayNotFoundError("No such replay.")
        return found


def load_replays(directory: Path) -> Replays:
    try:
        index: list[dict[str, Any]] = json.loads((directory / INDEX).read_text("utf-8"))
        by_id = {
            entry["id"]: json.loads((directory / f"{entry['id']}.json").read_text("utf-8"))
            for entry in index
        }
    except FileNotFoundError as missing:
        raise ReplaysMissingError(f"a recorded replay is missing: {missing.filename}") from None
    return Replays(index, by_id)
