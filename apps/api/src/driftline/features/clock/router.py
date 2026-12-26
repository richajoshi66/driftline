"""``GET /api/v1/clock`` for visitors, ``POST /internal/tick`` for the scheduler.

The scheduler's tick also drains the agent's work (``Agent.drain``): visitors
move the world, but only the scheduler spends model calls.

A visit advances the world too (at most every ``sim_visit_tick_seconds``), so the
replay catches up the moment someone arrives and nothing needs to run between
visits.
"""

import hmac
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel

from driftline.agents.runner import Agent
from driftline.core.db import Session
from driftline.core.errors import AppError
from driftline.core.settings import Settings
from driftline.features.models import Registry
from driftline.sim import ModelLookup, TickResult, Window, current, maybe_tick, tick, window_of

router = APIRouter(prefix="/api/v1/clock", tags=["clock"])
internal_router = APIRouter(prefix="/internal", tags=["internal"], include_in_schema=False)


class TickNotConfiguredError(AppError):
    status_code = 404
    code = "not_found"


class TickForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


def lookup(request: Request) -> ModelLookup:
    registry: Registry = request.app.state.models
    return lambda moment, at: registry.in_service(moment, at).artefact


class Clock(BaseModel):
    epoch: int
    dataset_time: datetime
    """Dataset local time, no offset: everything before it has happened."""
    window_start: date
    window_end: date
    speed: float
    caught_up: bool


class AgentRun(BaseModel):
    escalated: int
    recovered: int
    retried: int
    started: int


class Tick(BaseModel):
    epoch: int
    dataset_time: datetime
    applied: int
    caught_up: bool
    restarted: bool
    busy: bool = False
    """Another tick was running, so this one did nothing: that tick is doing the work."""
    agent: AgentRun | None = None
    """What the agent did after the tick; ``None`` when it is not running."""


def _tick_body(result: TickResult) -> Tick:
    return Tick(
        epoch=result.epoch,
        dataset_time=result.position,
        applied=result.applied,
        caught_up=result.caught_up,
        restarted=result.restarted,
    )


@router.get("")
async def clock(request: Request, session: Session) -> Clock:
    settings: Settings = request.app.state.settings
    now = datetime.now(UTC)
    result = await maybe_tick(session, settings, lookup(request), now)
    window: Window = window_of(settings)
    if result is not None:
        epoch, position, caught_up = result.epoch, result.position, result.caught_up
    else:  # a tick ran moments ago or is running now, so a clock row exists
        known = await current(session)
        if known is None:
            raise RuntimeError("the clock row disappeared between two reads")
        (epoch, position), caught_up = known, True
    return Clock(
        epoch=epoch,
        dataset_time=position,
        window_start=window.start,
        window_end=window.ends.date(),
        speed=settings.sim_speed,
        caught_up=caught_up,
    )


@internal_router.post("/tick")
async def scheduled_tick(
    request: Request,
    session: Session,
    x_tick_secret: Annotated[str | None, Header()] = None,
) -> Tick:
    settings: Settings = request.app.state.settings
    if settings.tick_secret is None:
        raise TickNotConfiguredError("Not found.")
    expected = settings.tick_secret.get_secret_value().encode()
    if x_tick_secret is None or not hmac.compare_digest(x_tick_secret.encode(), expected):
        raise TickForbiddenError("A valid X-Tick-Secret header is required.")
    result = await tick(session, settings, lookup(request), datetime.now(UTC), wait=False)
    if result is None:
        known = await current(session)
        if known is None:  # pragma: no cover - the running tick made the clock row
            raise RuntimeError("the clock has not started")
        epoch, position = known
        return Tick(
            epoch=epoch,
            dataset_time=position,
            applied=0,
            caught_up=False,
            restarted=False,
            busy=True,
        )
    body = _tick_body(result)
    agent: Agent | None = request.app.state.agent
    if agent is not None:
        done = await agent.drain()
        body.agent = AgentRun(
            escalated=done.escalated,
            recovered=done.recovered,
            retried=done.retried,
            started=done.started,
        )
    return body
