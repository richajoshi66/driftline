"""The carrier, simulated, with faults on purpose.

Olist has no carrier tracking data, so this module invents a carrier's view of
each parcel. It is part of the simulator because it reads the replay's script,
and it carries the simulator's one obligation: **say only what a carrier could
know at ``now``.**

* Scans sit at fixed offsets from the handover (received, departed, then one
  a day in transit), never spaced by the real transit time, and only up to
  ``now``. Delivery is reported only once it has happened.
* The carrier's estimate of delivery is the handover plus the platform's mean
  transit time in the 14 days before scoring: an as-of feature of the order's
  latest score, not its real delivery date.

Faults make the agent's investigation honest work: a timeout, an error, or a
**conflicting** answer (the carrier claims delivery that did not happen). They
are drawn from a hash of the order and the attempt, so the same order fails the
same way on every replay; that keeps recorded model runs replayable. Scenarios
can force a fault, or a free-text note, for one order.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.events.tables import RiskScore, Shipment
from driftline.sim.tables import ReplayOrder

Fault = Literal["timeout", "error", "conflict"]
FIRST_SCANS = ((timedelta(0), "received at the origin hub"), (timedelta(hours=18), "departed"))
DAILY = timedelta(days=1)


class CarrierTimeoutError(Exception):
    """The carrier did not answer in time."""


class CarrierError(Exception):
    """The carrier answered with an error."""


@dataclass(frozen=True)
class Faults:
    timeout: float = 0.05
    error: float = 0.03
    conflict: float = 0.03
    forced: Mapping[str, Fault] = field(default_factory=dict)
    """Per order: a fault that always happens (for scenarios)."""
    notes: Mapping[str, str] = field(default_factory=dict)
    """Per order: the carrier's free-text note, replacing the usual one (for scenarios)."""


@dataclass(frozen=True)
class Scan:
    at: datetime
    event: str


@dataclass(frozen=True)
class CarrierStatus:
    status: Literal["awaiting_pickup", "in_transit", "delivered"]
    scans: tuple[Scan, ...]
    estimated_delivery: datetime | None
    note: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "scans": [{"at": s.at.isoformat(), "event": s.event} for s in self.scans],
            "estimated_delivery": (
                self.estimated_delivery.isoformat() if self.estimated_delivery else None
            ),
            "note": self.note,
        }


def _draw(order_id: str, attempt: int) -> float:
    digest = hashlib.sha256(f"carrier|{order_id}|{attempt}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def fault_for(order_id: str, attempt: int, faults: Faults) -> Fault | None:
    if order_id in faults.forced:
        return faults.forced[order_id]
    u = _draw(order_id, attempt)
    if u < faults.timeout:
        return "timeout"
    if u < faults.timeout + faults.error:
        return "error"
    if u < faults.timeout + faults.error + faults.conflict:
        return "conflict"
    return None


def scans_until(handed_at: datetime, delivered_at: datetime | None, now: datetime) -> list[Scan]:
    """What the carrier has scanned by ``now``.

    It depends on the real delivery only once that delivery has happened.
    """
    delivered = delivered_at is not None and delivered_at <= now
    stop = delivered_at if delivered and delivered_at is not None else now
    scans = [Scan(handed_at + offset, event) for offset, event in FIRST_SCANS]
    at = handed_at + DAILY + timedelta(hours=12)
    while at <= stop:
        scans.append(Scan(at, "in transit"))
        at += DAILY
    scans = [s for s in scans if s.at <= stop and (not delivered or s.at < stop)]
    if delivered and delivered_at is not None:
        scans.append(Scan(delivered_at, "delivered"))
    return scans


async def carrier_status(
    session: AsyncSession,
    epoch: int,
    order_id: str,
    now: datetime,
    faults: Faults,
    attempt: int = 1,
) -> CarrierStatus:
    fault = fault_for(order_id, attempt, faults)
    if fault == "timeout":
        raise CarrierTimeoutError(f"the carrier did not answer for {order_id}")
    if fault == "error":
        raise CarrierError("the carrier answered 503: tracking temporarily unavailable")

    script = (
        await session.execute(
            select(ReplayOrder.handed_at, ReplayOrder.delivered_at, Shipment.customer_state)
            .join(
                Shipment,
                (Shipment.order_id == ReplayOrder.order_id) & (Shipment.epoch == epoch),
            )
            .where(ReplayOrder.order_id == order_id)
        )
    ).one()
    note = faults.notes.get(order_id, "")
    if script.handed_at is None or script.handed_at > now:
        return CarrierStatus(
            "awaiting_pickup", (), None, note or "Not yet received from the seller."
        )

    transit_days = (
        await session.execute(
            select(RiskScore.features["global_transit_days_14d"].as_float())
            .where(
                RiskScore.epoch == epoch,
                RiskScore.order_id == order_id,
                RiskScore.scored_at <= now,
            )
            .order_by(RiskScore.event_seq.desc())
            .limit(1)
        )
    ).scalar()
    estimate = script.handed_at + timedelta(days=transit_days) if transit_days is not None else None
    scans = scans_until(script.handed_at, script.delivered_at, now)
    if fault == "conflict" and not (script.delivered_at and script.delivered_at <= now):
        # The carrier's system is wrong: it claims a delivery that has not happened.
        claimed = Scan(now - timedelta(hours=1), "delivered")
        return CarrierStatus("delivered", (*scans, claimed), estimate, note or "Delivered.")
    if scans[-1].event == "delivered":
        return CarrierStatus("delivered", tuple(scans), estimate, note or "Delivered.")
    default = f"In transit to {script.customer_state}."
    return CarrierStatus("in_transit", tuple(scans), estimate, note or default)
