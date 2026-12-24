"""What has happened in the replayed world, and nothing that has not.

Every row is written by the replay tick at the dataset instant it describes.
Rows belong to an *epoch*: one pass of the clock through the replay window.
When the clock loops, the old epoch's rows are deleted and the world starts again.

Times are the dataset's own local time, without an offset, as Olist records them.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from driftline.core.db import Base

KINDS = ("ordered", "approved", "handed_to_carrier", "exception", "delivered")
"""Event kinds. ``exception`` marks a promised day that ended without a delivery."""

STATUSES = ("ordered", "approved", "handed_to_carrier", "delivered")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class Shipment(Base):
    """One order as the world knows it now: its latest status and latest score."""

    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(STATUSES)})", name="status"),
        CheckConstraint("p_late IS NULL OR p_late BETWEEN 0 AND 1", name="p_late"),
        Index("ix_shipments_queue", "epoch", "p_late"),
    )

    epoch: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    purchased_at: Mapped[datetime] = mapped_column(DateTime)
    promised_end: Mapped[datetime] = mapped_column(DateTime)
    customer_state: Mapped[str] = mapped_column(String(8))
    seller_state: Mapped[str] = mapped_column(String(8))
    category: Mapped[str] = mapped_column(String(128))
    total_price: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    late_by_rule: Mapped[bool] = mapped_column(default=False)
    """Handed to the carrier after its promised day: late by definition, not scored."""
    promise_passed: Mapped[bool] = mapped_column(default=False)
    p_late: Mapped[float | None] = mapped_column(Float)
    moment: Mapped[str | None] = mapped_column(String(32))
    model_version: Mapped[str | None] = mapped_column(String(64))
    scored_at: Mapped[datetime | None] = mapped_column(DateTime)
    top_factors: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)


class ShipmentEvent(Base):
    """Append-only. ``id`` is the event's position in the log."""

    __tablename__ = "shipment_events"
    __table_args__ = (
        UniqueConstraint("epoch", "order_id", "seq", name="uq_shipment_events_order_seq"),
        CheckConstraint(f"kind IN ({_in(KINDS)})", name="kind"),
        ForeignKeyConstraint(
            ["epoch", "order_id"], ["shipments.epoch", "shipments.order_id"], ondelete="CASCADE"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    epoch: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class RiskScore(Base):
    """Every score ever given, with the model version and the reasons."""

    __tablename__ = "risk_scores"
    __table_args__ = (
        CheckConstraint("p_late BETWEEN 0 AND 1", name="p_late"),
        ForeignKeyConstraint(
            ["epoch", "order_id"], ["shipments.epoch", "shipments.order_id"], ondelete="CASCADE"
        ),
    )

    epoch: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    moment: Mapped[str] = mapped_column(String(32))
    p_late: Mapped[float] = mapped_column(Float)
    top_factors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    scored_at: Mapped[datetime] = mapped_column(DateTime)
    features: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    """The as-of feature values the score was computed from: what was known then.
    The agent's tools read the seller's and the route's history from here."""


class Outbox(Base):
    """Notifications for the live stream, in order. ``id`` is the stream position."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    epoch: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
