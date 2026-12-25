"""In-memory stand-ins for the graph's ports, and a scripted model."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from driftline.agents.ports import CaseFacts, Decided, ReadTool, StepKind, StepStatus
from driftline.ai import (
    MissingRecordingError,
    ModelError,
    ModelSpec,
    Reply,
    StructuredRequest,
    StructuredResponse,
    Usage,
)

OPENED = datetime(2018, 5, 10, 9, 0)
PROMISED = datetime(2018, 5, 12, 23, 59, 59)


def facts(case_id: str = "case-1", **overrides: Any) -> CaseFacts:
    values: dict[str, Any] = {
        "case_id": case_id,
        "epoch": 1,
        "order_id": "3b4f8e1a9c",
        "kind": "at_risk",
        "severity": "high",
        "state": "opened",
        "opened_at": OPENED,
        "promised_end": PROMISED,
        "status": "handed_to_carrier",
        "p_late": 0.62,
        "moment": "handed_to_carrier",
        "model_version": "logistic@2018-05",
        "late_by_rule": False,
        "promise_passed": False,
        "customer_state": "RJ",
        "seller_state": "SP",
        "category": "housewares",
        "total_price": 120.0,
        "top_factors": [],
    }
    values.update(overrides)
    return CaseFacts(**values)


@dataclass
class FakeStore:
    cases: dict[str, CaseFacts] = field(default_factory=dict)
    now_at: datetime = OPENED + timedelta(hours=1)
    delivered: set[str] = field(default_factory=set)
    states: dict[str, dict[str, Any]] = field(default_factory=dict)
    proposals: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    decisions: list[Decided] = field(default_factory=list)
    actions: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[tuple[str, str]] = field(default_factory=list)
    crash_on_finish: Callable[[str], bool] = lambda _key: False

    def add(self, case: CaseFacts) -> None:
        self.cases[case.case_id] = case

    def state(self, case_id: str) -> str:
        return str(self.states[case_id]["state"])

    def decide(self, **values: Any) -> int:
        defaults: dict[str, Any] = {
            "action": "approve",
            "role": "coordinator",
            "position": 0,
            "actions": None,
            "reason": None,
            "decided_at": self.now_at,
        }
        defaults.update(values)
        self.decisions.append(Decided(**defaults))
        return len(self.decisions)

    async def load(self, case_id: str) -> CaseFacts:
        return self.cases[case_id]

    async def now(self) -> datetime:
        return self.now_at

    async def delivered_by(self, case: CaseFacts, at: datetime) -> bool:
        return case.case_id in self.delivered

    async def set_state(self, case_id: str, state: str, **fields: Any) -> None:
        self.states.setdefault(case_id, {}).update(state=state, **fields)
        self.history.append((case_id, state))

    async def save_proposals(self, case_id: str, options: list[dict[str, Any]]) -> None:
        self.proposals[case_id] = options

    async def decision(self, decision_id: int) -> Decided:
        return self.decisions[decision_id - 1]

    async def begin_action(self, case_id: str, kind: str, payload: dict[str, Any], key: str) -> str:
        row = self.actions.setdefault(key, {"kind": kind, "status": "pending", "attempts": 0})
        row["attempts"] += 1
        return str(row["status"])

    async def finish_action(self, key: str, error: str | None) -> None:
        if self.crash_on_finish(key):
            raise CrashError(f"died before recording {key}")
        self.actions[key]["status"] = "failed" if error else "done"


class CrashError(Exception):
    """Stands for the process dying: nothing in the graph catches it."""


Behaviour = Callable[[CaseFacts, int], dict[str, Any]]


def default_reads() -> dict[str, Behaviour]:
    return {
        "get_order": lambda c, _a: {"status": c.status, "events": []},
        "get_carrier_status": lambda _c, _a: {
            "status": "in_transit",
            "scans": [],
            "estimated_delivery": "2018-05-11T12:00:00",
            "note": "In transit to RJ.",
        },
        "get_seller_history": lambda _c, _a: {"seller_late_rate_90d": 0.1},
        "get_route_conditions": lambda _c, _a: {"lane_late_rate_90d": 0.2},
        "find_similar_cases": lambda _c, _a: {"cases": []},
    }


@dataclass
class FakeTools:
    reads: dict[str, Behaviour] = field(default_factory=default_reads)
    calls: list[tuple[str, int]] = field(default_factory=list)
    effects_by_key: dict[str, dict[str, Any]] = field(default_factory=dict)
    performed: list[str] = field(default_factory=list)
    crash_before_effect: Callable[[str], bool] = lambda _key: False
    crash_after_effect: Callable[[str], bool] = lambda _key: False
    fail: set[str] = field(default_factory=set)

    async def read(self, tool: ReadTool, case: CaseFacts, attempt: int) -> dict[str, Any]:
        self.calls.append((tool, attempt))
        return self.reads[tool](case, attempt)

    async def perform(
        self, case: CaseFacts, kind: str, payload: dict[str, Any], key: str, at: datetime
    ) -> bool:
        self.performed.append(key)
        if self.crash_before_effect(key):
            raise CrashError(f"died before doing {key}")
        if kind in self.fail:
            raise ValueError(f"{kind} refused")
        new = key not in self.effects_by_key
        self.effects_by_key.setdefault(key, {"kind": kind, "payload": payload})
        if self.crash_after_effect(key):
            raise CrashError(f"died after doing {key}")
        return new

    async def effects(self, case: CaseFacts) -> list[dict[str, Any]]:
        return [{"kind": e["kind"], "key": k} for k, e in self.effects_by_key.items()]


@dataclass
class FakeJournal:
    steps: list[dict[str, Any]] = field(default_factory=list)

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
    ) -> None:
        self.steps.append(
            {
                "case_id": case_id,
                "node": node,
                "kind": kind,
                "name": name,
                "status": status,
                "detail": detail,
            }
        )

    def named(self, node: str, kind: str | None = None) -> list[dict[str, Any]]:
        return [s for s in self.steps if s["node"] == node and (kind is None or s["kind"] == kind)]


def option(title: str, *actions: dict[str, Any]) -> dict[str, Any]:
    return {"title": title, "rationale": f"because {title}", "actions": list(actions)}


NOTIFY = {"kind": "notify_customer", "message": "Your parcel is running late; new estimate Friday."}
TICKET = {"kind": "open_carrier_ticket"}
VOUCHER_20 = {"kind": "goodwill_voucher", "voucher_amount": 20}
VOUCHER_40 = {"kind": "goodwill_voucher", "voucher_amount": 40}


def plan(
    *options: dict[str, Any], recommended: int = 0, assessment: str = "Late on the lane."
) -> str:
    return json.dumps(
        {"assessment": assessment, "options": list(options), "recommended": recommended}
    )


DEFAULT_PLAN = plan(option("tell and chase", NOTIFY, TICKET), option("do nothing"))


@dataclass
class ScriptedModels:
    """Answers ``plan.strong`` and ``note.fast`` from a script; can fail on demand."""

    plan_text: str = DEFAULT_PLAN
    note_text: str = json.dumps({"note": "Customer told; carrier chased."})
    plan_error: ModelError | None = None
    note_error: ModelError | None = None
    requests: list[tuple[str, StructuredRequest]] = field(default_factory=list)

    async def generate(self, logical_name: str, request: StructuredRequest) -> Reply:
        self.requests.append((logical_name, request))
        error = self.plan_error if logical_name == "plan.strong" else self.note_error
        if error is not None:
            raise error
        text = self.plan_text if logical_name == "plan.strong" else self.note_text
        spec = ModelSpec(logical_name, "fake", f"fake-{logical_name}")
        response = StructuredResponse(text, Usage(100, 50, 10), spec.model, 12.0)
        return Reply(spec, response, 0.0001, request.prompt_version)

    def replaying_nothing(self) -> "ScriptedModels":
        return replace(self, plan_error=MissingRecordingError("no recording for plan.strong"))
