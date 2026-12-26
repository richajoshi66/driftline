"""``/api/v1/replays``: twelve recorded runs of the scenario suite, labelled with their planner."""

from typing import Annotated, Any

from fastapi import APIRouter, Path, Request

from driftline.features.replays.service import Replays

router = APIRouter(prefix="/api/v1/replays", tags=["replays"])


def _replays(request: Request) -> Replays:
    replays: Replays = request.app.state.replays
    return replays


@router.get("")
def replay_list(request: Request) -> list[dict[str, Any]]:
    """Each replay's scenario, group, planner, recording date and outcome."""
    return _replays(request).index


@router.get("/{replay_id}")
def replay_detail(
    request: Request, replay_id: Annotated[str, Path(max_length=64)]
) -> dict[str, Any]:
    """The whole run: steps, options with what the policy said, decisions, effects, grades."""
    return _replays(request).get(replay_id)
