"""What the graph needs from the world, as interfaces.

The graph's nodes call these and nothing else, so the same graph runs against
the database and the simulated systems (``driftline.agents.db``) or against
in-memory fakes in unit tests.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from driftline.ai import Reply, StructuredRequest

ReadTool = Literal[
    "get_order",
    "get_carrier_status",
    "get_seller_history",
    "get_route_conditions",
    "find_similar_cases",
]
StepKind = Literal["node", "tool", "model", "policy", "decision"]
StepStatus = Literal["ok", "error", "timeout", "skipped"]


class ToolTimeoutError(Exception):
    """A tool did not answer within its time limit."""


class ToolFailedError(Exception):
    """A tool answered with an error."""


@dataclass(frozen=True)
class CaseFacts:
    case_id: str
    epoch: int
    order_id: str
    kind: str
    severity: str
    state: str
    opened_at: datetime
    """The instant the agent investigates as of: what was known when the case opened."""
    promised_end: datetime
    status: str
    p_late: float | None
    moment: str | None
    model_version: str | None
    late_by_rule: bool
    promise_passed: bool
    customer_state: str
    seller_state: str
    category: str
    total_price: float | None
    top_factors: list[dict[str, Any]]

    def for_prompt(self) -> dict[str, Any]:
        """The case as the models see it: no case id, no wall times."""
        return {
            "order_id": self.order_id,
            "trigger": self.kind,
            "severity": self.severity,
            "as_of": self.opened_at.isoformat(),
            "promised_end_of_day": self.promised_end.isoformat(),
            "status": self.status,
            "p_late": None if self.p_late is None else round(self.p_late, 4),
            "scored_at": self.moment,
            "late_by_rule": self.late_by_rule,
            "promise_passed": self.promise_passed,
            "route": f"{self.seller_state} -> {self.customer_state}",
            "category": self.category,
            "total_price_brl": self.total_price,
            "top_factors": self.top_factors,
        }


@dataclass(frozen=True)
class Decided:
    """A decision as the graph reads it on resume."""

    action: Literal["approve", "edit", "reject", "timeout"]
    role: str | None
    position: int | None
    actions: list[dict[str, Any]] | None
    reason: str | None
    decided_at: datetime


class Store(Protocol):
    async def load(self, case_id: str) -> CaseFacts: ...
    async def now(self) -> datetime:
        """The dataset instant the world has reached."""
        ...

    async def delivered_by(self, case: CaseFacts, at: datetime) -> bool: ...
    async def set_state(self, case_id: str, state: str, **fields: Any) -> None: ...
    async def save_proposals(self, case_id: str, options: list[dict[str, Any]]) -> None:
        """Replace the case's proposals (a re-run of the node writes the same rows)."""
        ...

    async def decision(self, decision_id: int) -> Decided: ...
    async def begin_action(self, case_id: str, kind: str, payload: dict[str, Any], key: str) -> str:
        """Register the action under its key; returns its status (``pending`` or ``done``)."""
        ...

    async def finish_action(self, key: str, error: str | None) -> None: ...


class Toolbox(Protocol):
    async def read(self, tool: ReadTool, case: CaseFacts, attempt: int) -> dict[str, Any]: ...
    async def perform(
        self, case: CaseFacts, kind: str, payload: dict[str, Any], key: str, at: datetime
    ) -> bool:
        """Do the action outside; False when that key was already done."""
        ...

    async def effects(self, case: CaseFacts) -> list[dict[str, Any]]: ...


class Models(Protocol):
    """The model gateway, as the graph uses it."""

    async def generate(self, logical_name: str, request: StructuredRequest) -> Reply: ...


class Journal(Protocol):
    async def step(
        self,
        case_id: str,
        node: str,
        kind: StepKind,
        name: str,
        status: StepStatus,
        latency_ms: float,
        detail: dict[str, Any],
        reply: Reply | None = None,
    ) -> None: ...
