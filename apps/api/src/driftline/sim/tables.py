"""The replay's script: every order of the window, with its whole future.

This is the one place outside the training code that holds what will happen:
delivery times, and the as-of features precomputed for each scoring moment.
Only ``driftline.sim`` may read it (architecture rule ``sim-script-private``).
Everything else sees the world through the event log, which the tick writes one
instant at a time.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, DateTime, Float, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from driftline.core.db import Base


class ReplayOrder(Base):
    __tablename__ = "replay_orders"

    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    purchased_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    handed_at: Mapped[datetime | None] = mapped_column(DateTime)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime)
    promised_end: Mapped[datetime] = mapped_column(DateTime)
    customer_state: Mapped[str] = mapped_column(String(8))
    seller_state: Mapped[str] = mapped_column(String(8))
    category: Mapped[str] = mapped_column(String(128))
    total_price: Mapped[float | None] = mapped_column(Float)
    features_ordered: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """As of the purchase, from ``driftline.ml.features.build_features``."""
    features_handed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    """As of the handover; absent when there is no valid handover."""


class SimClock(Base):
    """One row: where the replay has got to."""

    __tablename__ = "sim_clock"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer)
    window_start: Mapped[date] = mapped_column(Date)
    window_days: Mapped[int] = mapped_column(Integer)
    speed: Mapped[float] = mapped_column(Float)
    wall_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    position: Mapped[datetime] = mapped_column(DateTime)
    """Every event before this dataset instant has been applied, none at or after it."""
    last_tick_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
