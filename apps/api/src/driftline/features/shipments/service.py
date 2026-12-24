"""Read the event log: the queue now, and notifications since a position.

The queue ranks open shipments (not yet delivered): late by rule first, since
they are late by definition, then by the probability of the latest score. Keyset
pagination on that order keeps pages stable while new events arrive.
"""

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Integer, Select, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.core.errors import AppError
from driftline.events import Outbox, Shipment


class BadCursorError(AppError):
    status_code = 400
    code = "bad_cursor"


@dataclass(frozen=True)
class Page:
    items: list[Shipment]
    next_cursor: str | None
    total: int


def _encode(shipment: Shipment) -> str:
    key = [int(shipment.late_by_rule), shipment.p_late, shipment.order_id]
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def _decode(cursor: str) -> tuple[int, float | None, str]:
    try:
        rule, p, order_id = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return int(rule), None if p is None else float(p), str(order_id)
    except (ValueError, TypeError) as invalid:
        raise BadCursorError("The cursor is not one this API issued.") from invalid


def _after(cursor: tuple[int, float | None, str]) -> Any:
    """Rows strictly after the cursor in (late_by_rule desc, p_late desc nulls last, order_id)."""
    rule, p, order_id = cursor
    s = Shipment
    rule_col = cast(s.late_by_rule, Integer)
    later_bucket = rule_col < rule
    same_bucket = rule_col == rule
    if p is None:
        within = and_(s.p_late.is_(None), s.order_id > order_id)
    else:
        within = or_(
            s.p_late < p,
            s.p_late.is_(None),
            and_(s.p_late == p, s.order_id > order_id),
        )
    return or_(later_bucket, and_(same_bucket, within))


def _open(epoch: int, min_risk: float | None) -> Select[Any]:
    query = select(Shipment).where(Shipment.epoch == epoch, Shipment.status != "delivered")
    if min_risk is not None:
        query = query.where(or_(Shipment.late_by_rule, Shipment.p_late >= min_risk))
    return query


async def queue(
    session: AsyncSession, epoch: int, min_risk: float | None, limit: int, cursor: str | None
) -> Page:
    base = _open(epoch, min_risk)
    total = (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    query = base.order_by(
        Shipment.late_by_rule.desc(), Shipment.p_late.desc().nulls_last(), Shipment.order_id
    )
    if cursor is not None:
        query = query.where(_after(_decode(cursor)))
    rows = list((await session.execute(query.limit(limit + 1))).scalars())
    items = rows[:limit]
    more = len(rows) > limit
    return Page(items, _encode(items[-1]) if more and items else None, int(total))


async def last_position(session: AsyncSession) -> int:
    return int((await session.execute(select(func.coalesce(func.max(Outbox.id), 0)))).scalar_one())


async def notifications(session: AsyncSession, after: int, limit: int) -> list[Outbox]:
    query = select(Outbox).where(Outbox.id > after).order_by(Outbox.id).limit(limit)
    return list((await session.execute(query)).scalars())


def warning_hours(promised_end: datetime, now: datetime) -> float:
    """Hours left until the promised day ends; negative once it has."""
    return (promised_end - now).total_seconds() / 3600
