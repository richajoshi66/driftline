"""When a case opens. Code decides; no model is involved.

Three triggers, all evaluated by the replay tick in the transaction that applies
the events, so a case never refers to something that has not happened yet:

* **The daily review list** (``at_risk``). At each dataset midnight, the day's
  ``review_cases_per_day`` highest-risk open shipments that have no case yet.
  This is the budget the model was evaluated against: recall within 50 reviews
  a day. A threshold on the probability was the alternative; on the holdout,
  acting above the expected-value threshold lost money (decision record 5).
* **A missed promise** (``missed_promise``): the promised day ended undelivered.
* **A late handover** (``late_handover``): handed to the carrier after the
  promised day, so late by rule.

One case per shipment per epoch: an order already in a case does not open another.
"""

import uuid
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.cases.tables import Case
from driftline.events.tables import Outbox, Shipment

Trigger = Literal["missed_promise", "late_handover"]


def severity(kind: str, p_late: float | None) -> str:
    """Rule-late and missed promises are high; review-list cases by their score."""
    if kind != "at_risk" or p_late is None:
        return "high"
    if p_late >= 0.5:
        return "high"
    return "medium" if p_late >= 0.25 else "low"


async def _open(session: AsyncSession, rows: list[dict[str, object]]) -> int:
    if not rows:
        return 0
    opened = (
        await session.execute(
            insert(Case)
            .values(rows)
            .on_conflict_do_nothing(constraint="uq_cases_epoch_order")
            .returning(Case.id, Case.epoch, Case.order_id, Case.kind, Case.severity)
        )
    ).all()
    if opened:
        session.add_all(
            Outbox(
                epoch=row.epoch,
                kind="case.opened",
                payload={
                    "case_id": row.id,
                    "order_id": row.order_id,
                    "kind": row.kind,
                    "severity": row.severity,
                },
            )
            for row in opened
        )
    return len(opened)


async def open_for(
    session: AsyncSession, epoch: int, triggers: list[tuple[str, Trigger, datetime]]
) -> int:
    """Open a case for each (order, trigger, instant) whose order has none yet."""
    return await _open(
        session,
        [
            {
                "id": str(uuid.uuid4()),
                "epoch": epoch,
                "order_id": order_id,
                "kind": kind,
                "severity": severity(kind, None),
                "state": "opened",
                "opened_at": at,
            }
            for order_id, kind, at in triggers
        ],
    )


async def open_review_list(
    session: AsyncSession, epoch: int, midnight: datetime, limit: int
) -> int:
    """The review list for the day that ends at ``midnight``."""
    no_case = (
        ~select(Case.id)
        .where(and_(Case.epoch == Shipment.epoch, Case.order_id == Shipment.order_id))
        .exists()
    )
    top = (
        await session.execute(
            select(Shipment.order_id, Shipment.p_late, Shipment.model_version)
            .where(
                Shipment.epoch == epoch,
                Shipment.status != "delivered",
                Shipment.p_late.is_not(None),
                no_case,
            )
            .order_by(Shipment.p_late.desc(), Shipment.order_id)
            .limit(limit)
        )
    ).all()
    review_day = (midnight - timedelta(days=1)).date()
    return await _open(
        session,
        [
            {
                "id": str(uuid.uuid4()),
                "epoch": epoch,
                "order_id": row.order_id,
                "kind": "at_risk",
                "severity": severity("at_risk", row.p_late),
                "state": "opened",
                "opened_at": midnight,
                "review_day": review_day,
                "p_late": row.p_late,
                "model_version": row.model_version,
            }
            for row in top
        ],
    )
