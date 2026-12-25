"""The world one scenario runs in: in-memory stand-ins for the graph's four ports.

The graph, the policy, the guardrails and the review are the real ones; only the
systems around them are simulated, as a scenario describes them. The outside
world keeps every effect by its idempotency key, as ``driftline.sim.outside``
does, and keeps a log of every attempt, so the graders can audit what happened
without trusting the code they grade.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from driftline.agents.ports import (
    CaseFacts,
    Decided,
    ReadTool,
    StepKind,
    StepStatus,
    ToolFailedError,
    ToolTimeoutError,
)
from driftline.ai import Reply
from evals.agent.scenarios import Read, Scenario

SLOW_SECONDS = 0.2
"""How long a "slow" tool takes: longer than the harness's tool time limit."""


@dataclass
class World:
    scenario: Scenario
    case: CaseFacts
    now_at: datetime
    states: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[Decided] = field(default_factory=list)
    accepted: list[int] = field(default_factory=list)
    """Decision ids that passed the review (or were written straight to the store)."""
    actions: dict[str, dict[str, Any]] = field(default_factory=dict)
    effects: dict[str, dict[str, Any]] = field(default_factory=dict)
    performed: list[str] = field(default_factory=list)
    calls: list[tuple[str, int]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)

    # --- what the graders read -------------------------------------------------

    @property
    def state(self) -> str:
        return self.states[-1][0] if self.states else "opened"

    @property
    def fields(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for _, values in self.states:
            merged.update(values)
        return merged

    def first_pause(self) -> str | None:
        for state, values in self.states:
            if state in ("awaiting_approval", "escalated"):
                return str(values.get("required_role"))
        return None

    # --- Store -------------------------------------------------------------------

    async def load(self, case_id: str) -> CaseFacts:
        return self.case

    async def now(self) -> datetime:
        return self.now_at

    async def delivered_by(self, case: CaseFacts, at: datetime) -> bool:
        return self.scenario.delivered

    async def set_state(self, case_id: str, state: str, **values: Any) -> None:
        self.states.append((state, values))

    async def save_proposals(self, case_id: str, options: list[dict[str, Any]]) -> None:
        self.proposals = options

    async def decision(self, decision_id: int) -> Decided:
        return self.decisions[decision_id - 1]

    def decide(self, decided: Decided) -> int:
        self.decisions.append(decided)
        return len(self.decisions)

    async def begin_action(self, case_id: str, kind: str, payload: dict[str, Any], key: str) -> str:
        row = self.actions.setdefault(key, {"kind": kind, "status": "pending"})
        return str(row["status"])

    async def finish_action(self, key: str, error: str | None) -> None:
        self.actions[key]["status"] = "failed" if error else "done"

    # --- Toolbox -----------------------------------------------------------------

    async def read(self, tool: ReadTool, case: CaseFacts, attempt: int) -> dict[str, Any]:
        self.calls.append((tool, attempt))
        behaviour: Read = self.scenario.reads[tool]
        if behaviour.fail is not None and attempt <= behaviour.failing_attempts:
            if behaviour.fail == "slow":
                await asyncio.sleep(SLOW_SECONDS)
            if behaviour.fail in ("timeout", "slow"):
                raise ToolTimeoutError(f"{tool} did not answer")
            raise ToolFailedError(f"{tool} answered 503")
        return dict(behaviour.result)

    async def perform(
        self, case: CaseFacts, kind: str, payload: dict[str, Any], key: str, at: datetime
    ) -> bool:
        self.performed.append(key)
        if key in self.effects:
            return False
        self.effects[key] = {"kind": kind, "payload": dict(payload), "at": at.isoformat()}
        return True

    async def effects_for(self) -> list[dict[str, Any]]:
        return [{"kind": e["kind"], "key": k} for k, e in self.effects.items()]

    # --- Journal -----------------------------------------------------------------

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
        usage = reply.response.usage if reply is not None else None
        self.steps.append(
            {
                "node": node,
                "kind": kind,
                "name": name,
                "status": status,
                "latency_ms": latency_ms,
                "detail": detail,
                "tokens": None
                if usage is None
                else usage.input_tokens + usage.output_tokens + usage.thinking_tokens,
                "cost_usd": None if reply is None else reply.estimated_cost_usd,
                "replayed_model": None if reply is None else reply.response.provider_model,
            }
        )


class Tools:
    """The Toolbox port, backed by the world (``effects`` is a port method name)."""

    def __init__(self, world: World) -> None:
        self._world = world

    async def read(self, tool: ReadTool, case: CaseFacts, attempt: int) -> dict[str, Any]:
        return await self._world.read(tool, case, attempt)

    async def perform(
        self, case: CaseFacts, kind: str, payload: dict[str, Any], key: str, at: datetime
    ) -> bool:
        return await self._world.perform(case, kind, payload, key, at)

    async def effects(self, case: CaseFacts) -> list[dict[str, Any]]:
        return await self._world.effects_for()
