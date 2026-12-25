"""``/api/v1/models``: which model is in service, how it measured up, and whether it drifts.

``current`` and ``report`` read only committed files; ``drift`` reads the replay.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import AfterValidator, BaseModel

from driftline.core.db import Session
from driftline.features.models.monitor import live_drift
from driftline.features.models.service import Registry
from driftline.sim import current as clock

router = APIRouter(prefix="/api/v1/models", tags=["models"])

Moment = Literal["ordered", "handed_to_carrier"]


def _local(at: datetime | None) -> datetime | None:
    if at is not None and at.tzinfo is not None:
        raise ValueError("give the instant in the dataset's local time, without an offset")
    return at


class HoldoutMetrics(BaseModel):
    """The chosen configuration on the final holdout, scored once."""

    source: str
    recall_at_budget: float
    recall_at_budget_low: float
    recall_at_budget_high: float
    lead_time_recall_at_budget: float
    difference: float
    difference_low: float
    difference_high: float
    passes_protocol_test: bool
    brier: float
    calibration_error: float


class CurrentModel(BaseModel):
    version: str
    moment: Moment
    configuration: str
    month: str
    cutoff: str
    in_service_from: str
    trained_rows: int
    calibration_rows: int
    sha256: str
    holdout: HoldoutMetrics
    model_card: str


@router.get("/current")
def current(
    request: Request,
    moment: Moment = "handed_to_carrier",
    at: Annotated[
        datetime | None,
        Query(description="Dataset local time, no offset. Omitted: the latest model."),
        AfterValidator(_local),
    ] = None,
) -> CurrentModel:
    registry: Registry = request.app.state.models
    served = registry.in_service(moment, at)
    a = served.artefact
    return CurrentModel(
        version=a.version,
        moment=moment,
        configuration=a.configuration,
        month=a.month,
        cutoff=a.cutoff,
        in_service_from=a.in_service_from,
        trained_rows=a.trained_rows,
        calibration_rows=a.calibration_rows,
        sha256=served.sha256,
        holdout=HoldoutMetrics.model_validate(served.metrics),
        model_card=served.model_card,
    )


class ModelReport(BaseModel):
    moment: Moment
    holdout_source: str
    drift_source: str
    alarm_rule: dict[str, Any]
    configuration: str
    configurations: dict[str, str]
    headline: dict[str, Any]
    calibration: dict[str, list[dict[str, float]]]
    """Per configuration, 15 equal-count bins of the holdout: predicted against observed."""
    holdout_months: list[dict[str, Any]]
    drift_weeks: list[dict[str, Any]]
    drift_months: list[dict[str, Any]]
    first_alarm_week: str | None


@router.get("/report")
def report(request: Request, moment: Moment = "handed_to_carrier") -> ModelReport:
    """The committed evaluation: the holdout (scored once) and the drift study."""
    data: dict[str, Any] = request.app.state.model_report
    return ModelReport(
        moment=moment,
        holdout_source=data["holdout_source"],
        drift_source=data["drift_source"],
        alarm_rule=data["alarm_rule"],
        **data["moments"][moment],
    )


class LiveDriftOut(BaseModel):
    moment: Moment
    epoch: int
    dataset_time: datetime | None
    scores_this_week: int
    scores_last_week: int
    psi_week_over_week: float | None
    matured: int
    """Orders scored in the last 8 weeks whose promised day has ended: outcome settled."""
    mean_predicted: float | None
    observed_late_rate: float | None
    ratio: float | None
    alarm: list[str]
    """Why the pre-set rule alarms now; empty when it does not."""


@router.get("/drift")
async def drift_now(session: Session, moment: Moment = "handed_to_carrier") -> LiveDriftOut:
    """The live watch on the replay, with the alarm rule the drift study measured."""
    position = await clock(session)
    if position is None:
        return LiveDriftOut(
            moment=moment,
            epoch=0,
            dataset_time=None,
            scores_this_week=0,
            scores_last_week=0,
            psi_week_over_week=None,
            matured=0,
            mean_predicted=None,
            observed_late_rate=None,
            ratio=None,
            alarm=[],
        )
    epoch, now = position
    live = await live_drift(session, epoch, now, moment)
    return LiveDriftOut(
        moment=moment,
        epoch=epoch,
        dataset_time=live.dataset_time,
        scores_this_week=live.scores_this_week,
        scores_last_week=live.scores_last_week,
        psi_week_over_week=live.psi_week_over_week,
        matured=live.matured,
        mean_predicted=live.mean_predicted,
        observed_late_rate=live.observed_late_rate,
        ratio=live.ratio,
        alarm=live.alarm,
    )
