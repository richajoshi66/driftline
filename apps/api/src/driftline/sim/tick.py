"""Advance the replayed world to the wall clock's instant, and score what happened.

One tick, in one transaction, under an advisory lock so two ticks never interleave.
A visit or the scheduler that finds a tick already running does not wait for it
(``wait=False``): the running tick is doing the work, and a request queued behind
it would hold a pooled connection for seconds. The load test found that (see
``load/RESULTS.md``).

1. Work out the dataset instant the wall clock corresponds to (``clock.locate``).
   If the replay has looped, delete the old epoch and start an empty world.
2. Read from the script every event in ``[position, target)``, in time order:
   purchase, approval, handover, the end of a promised day without a delivery,
   delivery. At most ``sim_max_events_per_tick`` of them; the rest wait.
3. Append them to the event log, update each shipment, score the purchases and
   handovers with the model **in service at that instant**, and write one
   outbox notification per event for the live stream.
4. Open cases (``driftline.cases.opening``): at once for a missed promise or a
   handover after the promised day, and at each dataset midnight for that day's
   review list. The work is split at midnights, so the review list sees the world
   exactly as it stood when the day ended, however large the tick.
5. Move the position to where it stopped.

Applying the same instant twice is impossible: events are read from
``position`` onwards and the position moves in the same transaction. The
unique ``(epoch, order_id, seq)`` key backs that up.
"""

import asyncio
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, overload

import pandas as pd
from sqlalchemy import Select, delete, insert, literal, select, text, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.cases.opening import Trigger, open_for, open_review_list
from driftline.core.settings import Settings
from driftline.events.tables import Outbox, RiskScore, Shipment, ShipmentEvent
from driftline.ml.artefact import Artefact
from driftline.sim.clock import Window, locate
from driftline.sim.tables import ReplayOrder, SimClock

LOCK_KEY = 4_137_001
"""The advisory lock every tick takes, so two ticks never interleave."""

SEQ = {"ordered": 1, "approved": 2, "handed_to_carrier": 3, "exception": 4, "delivered": 5}
"""Each kind happens at most once per order, so its sequence number is fixed."""

TOP_FACTORS = 3
STEP = timedelta(microseconds=1)

ModelLookup = Callable[[str, datetime], Artefact]
"""The model in service for a moment at a dataset instant."""


@dataclass(frozen=True)
class Event:
    order_id: str
    kind: str
    at: datetime


@dataclass(frozen=True)
class TickResult:
    epoch: int
    position: datetime
    applied: int
    caught_up: bool
    """False when the event cap stopped the tick short of the wall clock's instant."""
    restarted: bool


def window_of(settings: Settings) -> Window:
    return Window(settings.sim_window_start, settings.sim_window_days)


async def _wipe(session: AsyncSession, epoch: int) -> None:
    """Delete an epoch's world and notifications; its events and scores go with it."""
    await session.execute(delete(Shipment).where(Shipment.epoch <= epoch))
    await session.execute(delete(Outbox).where(Outbox.epoch <= epoch))


async def _clock(session: AsyncSession, settings: Settings, now: datetime) -> tuple[SimClock, bool]:
    """The clock row, created or restarted if the replay settings changed."""
    window = window_of(settings)
    found = await session.execute(select(SimClock).where(SimClock.id == 1).with_for_update())
    clock = found.scalar_one_or_none()
    if clock is not None and (clock.window_start, clock.window_days, clock.speed) == (
        window.start,
        window.days,
        settings.sim_speed,
    ):
        return clock, False
    epoch = 1
    if clock is not None:
        epoch = clock.epoch + 1
        await session.delete(clock)
        await session.flush()
        await _wipe(session, clock.epoch)
    clock = SimClock(
        id=1,
        epoch=epoch,
        window_start=window.start,
        window_days=window.days,
        speed=settings.sim_speed,
        wall_started_at=now,
        position=window.begins,
        last_tick_at=now,
    )
    session.add(clock)
    await session.flush()
    return clock, True


def _events_query(window: Window, start: datetime, end: datetime) -> Select[Any]:
    r = ReplayOrder
    in_window = (r.purchased_at >= window.begins) & (r.purchased_at < window.ends)

    def part(kind: str, at: Any, *conditions: Any) -> Select[Any]:
        return select(
            r.order_id.label("order_id"),
            literal(kind).label("kind"),
            literal(SEQ[kind]).label("seq"),
            at.label("at"),
        ).where(in_window, at.is_not(None), at >= start, at < end, at < window.ends, *conditions)

    parts = union_all(
        part("ordered", r.purchased_at),
        part("approved", r.approved_at, r.approved_at >= r.purchased_at),
        part("handed_to_carrier", r.handed_at),
        part(
            "exception",
            r.promised_end,
            (r.delivered_at.is_(None)) | (r.delivered_at >= r.promised_end),
        ),
        part("delivered", r.delivered_at, r.delivered_at >= r.purchased_at),
    ).subquery()
    return select(parts).order_by(parts.c.at, parts.c.seq, parts.c.order_id)


async def _due(
    session: AsyncSession, window: Window, start: datetime, end: datetime, cap: int
) -> tuple[list[Event], datetime, bool]:
    """Events to apply now, the position after them, and whether that reaches ``end``."""
    rows = (await session.execute(_events_query(window, start, end).limit(cap))).all()
    events = [Event(r.order_id, r.kind, r.at) for r in rows]
    if len(events) < cap:
        return events, end, True
    stop = events[-1].at
    if stop > start:  # keep every event of one instant together: stop just before it
        return [e for e in events if e.at < stop], stop, False
    # More than ``cap`` events share one instant: apply all of them, then move on.
    rows = (await session.execute(_events_query(window, start, start + STEP))).all()
    return [Event(r.order_id, r.kind, r.at) for r in rows], start + STEP, end <= start + STEP


def _score(
    models: ModelLookup, moment: str, items: list[tuple[Event, dict[str, Any]]]
) -> dict[str, tuple[Artefact, float, list[dict[str, Any]]]]:
    """Score each (event, features) with the model in service at the event's instant."""
    groups: dict[str, tuple[Artefact, list[tuple[Event, dict[str, Any]]]]] = {}
    for event, features in items:
        artefact = models(moment, event.at)
        groups.setdefault(artefact.version, (artefact, []))[1].append((event, features))
    out: dict[str, tuple[Artefact, float, list[dict[str, Any]]]] = {}
    for artefact, members in groups.values():
        frame = pd.DataFrame([features for _, features in members])
        p = artefact.predict(frame)
        tops = artefact.top_factors(frame, TOP_FACTORS)
        for (event, _), probability, top in zip(members, p, tops, strict=True):
            factors = [
                {"feature": c.feature, "value": c.value, "contribution": c.contribution}
                for c in top
            ]
            out[event.order_id] = (artefact, float(probability), factors)
    return out


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


async def _apply(
    session: AsyncSession, epoch: int, events: list[Event], models: ModelLookup
) -> list[tuple[str, Trigger, datetime]]:
    """Apply the events; return the case triggers among them."""
    if not events:
        return []
    ids = sorted({e.order_id for e in events})
    script = {
        row.order_id: row
        for row in (
            await session.execute(select(ReplayOrder).where(ReplayOrder.order_id.in_(ids)))
        ).scalars()
    }

    ordered = [e for e in events if e.kind == "ordered"]
    if ordered:
        await session.execute(
            insert(Shipment),
            [
                {
                    "epoch": epoch,
                    "order_id": e.order_id,
                    "purchased_at": script[e.order_id].purchased_at,
                    "promised_end": script[e.order_id].promised_end,
                    "customer_state": script[e.order_id].customer_state,
                    "seller_state": script[e.order_id].seller_state,
                    "category": script[e.order_id].category,
                    "total_price": script[e.order_id].total_price,
                    "status": "ordered",
                    "updated_at": e.at,
                }
                for e in ordered
            ],
        )

    late_by_rule = {
        e.order_id
        for e in events
        if e.kind == "handed_to_carrier" and script[e.order_id].features_handed is None
    }
    # Scoring is CPU work (pandas and numpy): off the event loop, so a large tick
    # does not stall every other request. One tick runs at a time (the lock).
    handed = [
        (e, features)
        for e in events
        if e.kind == "handed_to_carrier"
        and (features := script[e.order_id].features_handed) is not None
    ]
    scores = {
        "ordered": await asyncio.to_thread(
            _score, models, "ordered", [(e, script[e.order_id].features_ordered) for e in ordered]
        ),
        "handed_to_carrier": await asyncio.to_thread(_score, models, "handed_to_carrier", handed),
    }

    state: dict[str, dict[str, Any]] = defaultdict(dict)
    log, risks, notes = [], [], []
    triggers: list[tuple[str, Trigger, datetime]] = []
    for e in events:
        script_row = script[e.order_id]
        payload: dict[str, Any] = {}
        change: dict[str, Any] = {"updated_at": e.at}
        if e.kind == "ordered":
            payload = {
                "promised_end": _iso(script_row.promised_end),
                "customer_state": script_row.customer_state,
                "seller_state": script_row.seller_state,
                "category": script_row.category,
                "total_price": script_row.total_price,
            }
        elif e.kind == "approved":
            change["status"] = "approved"
        elif e.kind == "handed_to_carrier":
            change["status"] = "handed_to_carrier"
            payload = {"late_by_rule": e.order_id in late_by_rule}
            if e.order_id in late_by_rule:
                change.update(late_by_rule=True, p_late=None, moment=None, top_factors=None)
                triggers.append((e.order_id, "late_handover", e.at))
        elif e.kind == "exception":
            change["promise_passed"] = True
            triggers.append((e.order_id, "missed_promise", e.at))
            payload = {"reason": "the promised day ended without a delivery"}
        elif e.kind == "delivered":
            change["status"] = "delivered"
        scored = scores.get(e.kind, {}).get(e.order_id)
        if scored is not None:
            artefact, probability, factors = scored
            change.update(
                p_late=probability,
                moment=e.kind,
                model_version=artefact.version,
                scored_at=e.at,
                top_factors=factors,
            )
            risks.append(
                {
                    "epoch": epoch,
                    "order_id": e.order_id,
                    "event_seq": SEQ[e.kind],
                    "model_version": artefact.version,
                    "moment": e.kind,
                    "p_late": probability,
                    "top_factors": factors,
                    "scored_at": e.at,
                    "features": (
                        script_row.features_ordered
                        if e.kind == "ordered"
                        else script_row.features_handed
                    ),
                }
            )
        state[e.order_id].update(change)
        log.append(
            {
                "epoch": epoch,
                "order_id": e.order_id,
                "seq": SEQ[e.kind],
                "kind": e.kind,
                "occurred_at": e.at,
                "payload": payload,
            }
        )
        notes.append(
            {
                "epoch": epoch,
                "kind": "risk.updated" if scored is not None else "shipment.updated",
                "payload": {
                    "order_id": e.order_id,
                    "event": e.kind,
                    "at": e.at.isoformat(),
                    **{k: (_iso(v) if isinstance(v, datetime) else v) for k, v in change.items()},
                },
            }
        )

    await session.execute(insert(ShipmentEvent), log)
    if risks:
        await session.execute(insert(RiskScore), risks)
    await session.execute(
        update(Shipment),
        [{"epoch": epoch, "order_id": order_id, **change} for order_id, change in state.items()],
    )
    await session.execute(insert(Outbox), notes)
    return triggers


def _next_midnight(at: datetime) -> datetime:
    return datetime.combine(at.date() + timedelta(days=1), datetime.min.time())


@overload
async def tick(
    session: AsyncSession,
    settings: Settings,
    models: ModelLookup,
    now: datetime,
    *,
    wait: Literal[True] = True,
) -> TickResult: ...


@overload
async def tick(
    session: AsyncSession,
    settings: Settings,
    models: ModelLookup,
    now: datetime,
    *,
    wait: bool,
) -> TickResult | None: ...


async def tick(
    session: AsyncSession,
    settings: Settings,
    models: ModelLookup,
    now: datetime,
    *,
    wait: bool = True,
) -> TickResult | None:
    """Apply everything due by ``now`` (wall clock, with an offset) and commit.

    With ``wait=False``, return ``None`` at once if another tick holds the lock.
    """
    if wait:
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
    else:
        taken = await session.execute(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": LOCK_KEY}
        )
        if not taken.scalar():
            await session.rollback()
            return None
    clock, restarted = await _clock(session, settings, now)
    window = window_of(settings)
    target = locate(window, clock.speed, clock.wall_started_at, now)
    if target.epoch > clock.epoch:
        await _wipe(session, clock.epoch)
        clock.epoch = target.epoch
        clock.position = window.begins
        restarted = True
    if restarted:
        session.add(Outbox(epoch=clock.epoch, kind="clock.restarted", payload={}))
    budget = settings.sim_max_events_per_tick
    position, applied, caught_up = clock.position, 0, False
    while budget > 0:
        # Stop at the next midnight, so the review list sees the day as it ended.
        midnight = _next_midnight(position)
        end = min(target.position, midnight)
        events, reached, done = await _due(session, window, position, end, budget)
        triggers = await _apply(session, clock.epoch, events, models)
        await open_for(session, clock.epoch, triggers)
        applied += len(events)
        budget -= len(events)
        position = reached
        if done and reached == midnight:
            await open_review_list(session, clock.epoch, midnight, settings.review_cases_per_day)
        if not done:
            break
        if end == target.position:
            caught_up = True
            break
    clock.position = position
    clock.last_tick_at = now
    result = TickResult(clock.epoch, position, applied, caught_up, restarted)
    await session.commit()
    return result


async def maybe_tick(
    session: AsyncSession, settings: Settings, models: ModelLookup, now: datetime
) -> TickResult | None:
    """Tick on a visit, unless one ran in the last ``sim_visit_tick_seconds`` or one is running."""
    last = (await session.execute(select(SimClock.last_tick_at).where(SimClock.id == 1))).scalar()
    if last is not None and (now - last).total_seconds() < settings.sim_visit_tick_seconds:
        return None
    # Before the first tick there is nothing to read, so the first visits wait for it.
    return await tick(session, settings, models, now, wait=last is None)


async def current(session: AsyncSession) -> tuple[int, datetime] | None:
    """The epoch and position, without advancing; ``None`` before the first tick."""
    row = (await session.execute(select(SimClock.epoch, SimClock.position))).first()
    return None if row is None else (row.epoch, row.position)
