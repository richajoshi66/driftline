"""``GET /api/v1/models/current``: which model is in service, and how it measured up."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import AfterValidator, BaseModel

from driftline.features.models.service import Registry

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
