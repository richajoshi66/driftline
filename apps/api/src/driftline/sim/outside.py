"""The systems outside Driftline, simulated: the customer's inbox, the carrier's
ticket desk, the voucher service and the order system's promised date.

Each effect is stored under the idempotency key of the action that caused it,
and the key is unique. That is what makes "do it again" safe: a retried action
reaches the same row and changes nothing, exactly as a real API that honours an
``Idempotency-Key`` header would behave.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from driftline.core.db import Base

SYSTEMS = {
    "notify_customer": "customer_inbox",
    "open_carrier_ticket": "carrier_desk",
    "goodwill_voucher": "vouchers",
    "update_promise_date": "order_system",
}


class OutsideEffect(Base):
    __tablename__ = "outside_effects"
    __table_args__ = (
        ForeignKeyConstraint(
            ["epoch", "order_id"],
            ["shipments.epoch", "shipments.order_id"],
            ondelete="CASCADE",
            name="fk_outside_effects_shipment",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    epoch: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    system: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    at: Mapped[datetime] = mapped_column(DateTime)


@dataclass(frozen=True)
class Effect:
    kind: str
    system: str
    payload: dict[str, Any]
    idempotency_key: str
    at: datetime


async def perform(
    session: AsyncSession,
    *,
    epoch: int,
    order_id: str,
    kind: str,
    payload: dict[str, Any],
    key: str,
    at: datetime,
) -> bool:
    """Carry out one action in the outside world. False if that key was already done."""
    if kind not in SYSTEMS:
        raise ValueError(f"no outside system handles {kind}")
    statement = (
        insert(OutsideEffect)
        .values(
            epoch=epoch,
            order_id=order_id,
            system=SYSTEMS[kind],
            kind=kind,
            payload=payload,
            idempotency_key=key,
            at=at,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(OutsideEffect.id)
    )
    return (await session.execute(statement)).first() is not None


async def effects(session: AsyncSession, epoch: int, order_id: str) -> list[Effect]:
    rows = (
        await session.execute(
            select(OutsideEffect)
            .where(OutsideEffect.epoch == epoch, OutsideEffect.order_id == order_id)
            .order_by(OutsideEffect.id)
        )
    ).scalars()
    return [Effect(r.kind, r.system, r.payload, r.idempotency_key, r.at) for r in rows]
