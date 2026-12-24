"""``GET /api/v1/shipments`` (the queue) and ``GET /api/v1/stream`` (live updates).

Both advance the world first, at most every ``sim_visit_tick_seconds``: a visitor
watching the console is what moves the replay along.

The stream is server-sent events read from the outbox. Each event's ``id`` is
its outbox position, so a browser that reconnects sends ``Last-Event-ID`` and
misses nothing. Kinds: ``risk.updated`` (a new score), ``shipment.updated``
(any other event), ``clock.restarted`` (the replay looped: start again), and
``clock`` (the dataset time, sent on every poll, not stored).
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from driftline.core.db import DatabaseNotConfiguredError, Session
from driftline.core.settings import Settings
from driftline.events import Shipment
from driftline.features.models import Registry
from driftline.features.shipments.service import (
    last_position,
    notifications,
    queue,
    warning_hours,
)
from driftline.sim import ModelLookup, current, maybe_tick

router = APIRouter(prefix="/api/v1", tags=["shipments"])

BATCH = 500


def _lookup(request: Request) -> ModelLookup:
    registry: Registry = request.app.state.models
    return lambda moment, at: registry.in_service(moment, at).artefact


async def _advance(session: AsyncSession, request: Request) -> tuple[int, datetime]:
    settings: Settings = request.app.state.settings
    result = await maybe_tick(session, settings, _lookup(request), datetime.now(UTC))
    if result is not None:
        return result.epoch, result.position
    known = await current(session)
    if known is None:  # pragma: no cover - a tick has always run by now
        raise RuntimeError("the clock has not started")
    return known


class Factor(BaseModel):
    feature: str
    value: Any
    contribution: float
    """Change in the model's log-odds from the average training order."""


class QueueItem(BaseModel):
    order_id: str
    status: str
    p_late: float | None
    late_by_rule: bool
    promise_passed: bool
    moment: str | None
    model_version: str | None
    scored_at: datetime | None
    promised_end: datetime
    warning_hours: float
    customer_state: str
    seller_state: str
    category: str
    total_price: float | None
    top_factors: list[Factor]


class Queue(BaseModel):
    epoch: int
    dataset_time: datetime
    """Dataset local time, no offset."""
    total: int
    items: list[QueueItem]
    next_cursor: str | None


def _item(s: Shipment, now: datetime) -> QueueItem:
    return QueueItem(
        order_id=s.order_id,
        status=s.status,
        p_late=s.p_late,
        late_by_rule=s.late_by_rule,
        promise_passed=s.promise_passed,
        moment=s.moment,
        model_version=s.model_version,
        scored_at=s.scored_at,
        promised_end=s.promised_end,
        warning_hours=round(warning_hours(s.promised_end, now), 2),
        customer_state=s.customer_state,
        seller_state=s.seller_state,
        category=s.category,
        total_price=s.total_price,
        top_factors=[Factor(**f) for f in (s.top_factors or [])],
    )


@router.get("/shipments")
async def shipments(
    request: Request,
    session: Session,
    min_risk: Annotated[float | None, Query(ge=0, le=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> Queue:
    epoch, now = await _advance(session, request)
    page = await queue(session, epoch, min_risk, limit, cursor)
    return Queue(
        epoch=epoch,
        dataset_time=now,
        total=page.total,
        items=[_item(s, now) for s in page.items],
        next_cursor=page.next_cursor,
    )


def _frame(kind: str, data: dict[str, Any], event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {kind}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def _events(request: Request, after: int | None) -> AsyncIterator[str]:
    settings: Settings = request.app.state.settings
    factory: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    started = beat = time.monotonic()
    position = after
    yield "retry: 3000\n\n"
    while time.monotonic() - started < settings.stream_max_seconds:
        async with factory() as session:
            epoch, now = await _advance(session, request)
            if position is None:  # a new client sees only what happens from now on
                position = await last_position(session)
            batch = await notifications(session, position, BATCH)
        for note in batch:
            yield _frame(note.kind, {"epoch": note.epoch, **note.payload}, note.id)
            position = note.id
        yield _frame("clock", {"epoch": epoch, "dataset_time": now.isoformat()})
        if time.monotonic() - beat >= settings.stream_heartbeat_seconds:
            yield ": heartbeat\n\n"
            beat = time.monotonic()
        if await request.is_disconnected():
            return
        if len(batch) < BATCH:
            await asyncio.sleep(settings.stream_poll_seconds)


@router.get("/stream")
async def stream(
    request: Request,
    last_event_id: Annotated[str | None, Header()] = None,
    after: Annotated[int | None, Query(ge=0)] = None,
) -> StreamingResponse:
    if request.app.state.sessionmaker is None:
        raise DatabaseNotConfiguredError("This deployment has no database configured.")
    position = after
    if last_event_id is not None and last_event_id.isdigit():
        position = int(last_event_id)
    return StreamingResponse(
        _events(request, position),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
