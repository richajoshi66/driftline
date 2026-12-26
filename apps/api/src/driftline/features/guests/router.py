"""``GET /api/v1/session``: who the visitor is, their CSRF token, and their live runs left.

The first call sets the session cookie. The console calls it on load and sends
the token as ``X-CSRF-Token`` with every write. It answers without a database
too (with no runs counted), so the console's read-only pages always load.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from driftline.core.sessions import Visitor, current_visitor
from driftline.core.settings import Settings
from driftline.features.cases import live_runs_used

router = APIRouter(prefix="/api/v1", tags=["session"])
DAY = timedelta(hours=24)


class SessionOut(BaseModel):
    visitor: str
    """A short form of the visitor id, to show; the full id stays in the cookie."""
    csrf_token: str
    model_mode: str
    live_runs_per_day: int
    live_runs_left: int
    next_run_at: datetime | None
    """When a run frees up, if none is left."""


@router.get("/session")
async def session_info(
    request: Request, visitor: Annotated[Visitor, Depends(current_visitor)]
) -> SessionOut:
    settings: Settings = request.app.state.settings
    wall = datetime.now(UTC)
    used: list[datetime] = []
    if request.app.state.sessionmaker is not None:
        async with request.app.state.sessionmaker() as session:
            used = await live_runs_used(session, visitor.id, wall)
    left = max(0, settings.live_runs_per_visitor - len(used))
    return SessionOut(
        visitor=visitor.id[:8],
        csrf_token=visitor.csrf_token,
        model_mode=settings.model_mode,
        live_runs_per_day=settings.live_runs_per_visitor,
        live_runs_left=left,
        next_run_at=used[0] + DAY if used and not left else None,
    )
