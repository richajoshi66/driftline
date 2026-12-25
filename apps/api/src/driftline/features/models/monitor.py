"""What the Model page shows: the committed evaluation, and a live drift watch on the replay.

Two sources, kept apart and labelled so:

- **The report** comes from the committed ``ml/reports`` files (the holdout,
  scored once, and the drift study on the development months). It is loaded at
  start-up and never recomputed by the service.
- **The live watch** is computed from the replay's own risk scores and outcomes
  at the current dataset instant, with the same alarm rule the drift study
  measured (``driftline.ml.drift.alarm``). The study found that rule alarms
  nearly every week on this data; the console says so beside the indicator.

The live watch compares like with like:

- **Score shift** is the PSI of the last 7 dataset days of scores against the 7
  days before them (week over week), for one scoring moment.
- **Calibration** compares the mean predicted risk with the observed late rate
  among orders scored in the last 8 weeks whose promised day has ended. Their
  outcome is settled either way: delivered by then (on time) or not (late).

  "Delivered, or the promise passed" would be the wrong filter, and an easy one
  to write: an early delivery is known within days, a late one only when its
  promise passes weeks later, so a recent window would hold mostly the on-time
  orders and show the model wildly over-predicting. Filtering on the promise
  selects on a fact known at purchase, not on the outcome.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.events.tables import RiskScore, Shipment
from driftline.ml import drift

WEEK = timedelta(days=7)
SETTLED_WINDOW = timedelta(weeks=8)
CURVES = ("chosen", "best_gbm")


class ReportError(RuntimeError):
    """The committed reports are missing or malformed; the service does not start."""


def load_report(directory: Path) -> dict[str, Any]:
    """The parts of the committed reports the console draws, per scoring moment."""
    try:
        holdout = json.loads((directory / "holdout.json").read_text(encoding="utf-8"))
        study = json.loads((directory / drift.REPORT).read_text(encoding="utf-8"))
    except FileNotFoundError as missing:
        raise ReportError(f"a committed report is missing: {missing.filename}") from missing
    moments: dict[str, Any] = {}
    for moment, h in holdout["moments"].items():
        d = study["moments"][moment]
        moments[moment] = {
            "configuration": h["configurations"]["chosen"],
            "headline": h["headline"]["chosen"],
            "calibration": {name: h["calibration_curves"][name] for name in CURVES},
            "configurations": {name: h["configurations"][name] for name in CURVES},
            "holdout_months": h["slices"]["month"]["chosen"],
            "drift_weeks": d["weeks"],
            "drift_months": d["months"],
            "first_alarm_week": d["first_alarm_week"],
        }
    return {
        "holdout_source": "ml/reports/holdout.md",
        "drift_source": "ml/reports/drift.md",
        "alarm_rule": {
            "psi_above": study["psi_alarm"],
            "ratio_band": study["ratio_band"],
            "min_matured": study["min_matured"],
        },
        "moments": moments,
    }


@dataclass(frozen=True)
class LiveDrift:
    moment: str
    dataset_time: datetime
    scores_this_week: int
    scores_last_week: int
    psi_week_over_week: float | None
    matured: int
    mean_predicted: float | None
    observed_late_rate: float | None
    ratio: float | None
    alarm: list[str]


async def _scores(
    session: AsyncSession, epoch: int, moment: str, start: datetime, end: datetime
) -> np.ndarray:
    rows = await session.execute(
        select(RiskScore.p_late).where(
            RiskScore.epoch == epoch,
            RiskScore.moment == moment,
            RiskScore.scored_at >= start,
            RiskScore.scored_at < end,
        )
    )
    return np.array(rows.scalars().all(), dtype=float)


async def live_drift(session: AsyncSession, epoch: int, now: datetime, moment: str) -> LiveDrift:
    this_week = await _scores(session, epoch, moment, now - WEEK, now)
    last_week = await _scores(session, epoch, moment, now - 2 * WEEK, now - WEEK)
    shift = round(drift.psi(last_week, this_week), 4) if len(this_week) and len(last_week) else None
    # One score per order and moment: the latest made in the window.
    latest = (
        select(
            RiskScore.order_id,
            func.max(RiskScore.event_seq).label("seq"),
        )
        .where(
            RiskScore.epoch == epoch,
            RiskScore.moment == moment,
            RiskScore.scored_at >= now - SETTLED_WINDOW,
        )
        .group_by(RiskScore.order_id)
        .subquery()
    )
    outcomes = (
        await session.execute(
            select(RiskScore.p_late, Shipment.promise_passed)
            .join(
                latest,
                (latest.c.order_id == RiskScore.order_id) & (latest.c.seq == RiskScore.event_seq),
            )
            .join(
                Shipment,
                (Shipment.epoch == RiskScore.epoch) & (Shipment.order_id == RiskScore.order_id),
            )
            .where(
                RiskScore.epoch == epoch,
                RiskScore.moment == moment,
                Shipment.promised_end <= now,
            )
        )
    ).all()
    matured = len(outcomes)
    predicted = float(np.mean([o.p_late for o in outcomes])) if outcomes else None
    observed = float(np.mean([o.promise_passed for o in outcomes])) if outcomes else None
    ratio = observed / predicted if predicted and observed is not None else None
    return LiveDrift(
        moment=moment,
        dataset_time=now,
        scores_this_week=len(this_week),
        scores_last_week=len(last_week),
        psi_week_over_week=shift,
        matured=matured,
        mean_predicted=None if predicted is None else round(predicted, 4),
        observed_late_rate=None if observed is None else round(observed, 4),
        ratio=None if ratio is None else round(ratio, 3),
        alarm=drift.alarm(shift or 0.0, matured, ratio),
    )
