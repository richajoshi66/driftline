"""The case graph: investigate, plan, check, wait for a person, act, verify.

::

    triage ─┬─> carrier ─┐
            ├─> seller  ─┤
            ├─> route   ─┼─> plan ─> policy_check ─┬─> await_human ─┬─> execute ─> verify
            ├─> similar ─┘                         │       ^        ├─> reject
            └─> close <────────────────────────────┘       └ escalate <┘ (timeout)

Who decides what:

* **Code** routes, retries tools, flags conflicts and text that reads like an
  instruction, prices every option, decides who may approve it, checks the
  decided actions once more before doing them, keys every action, and decides
  the final state.
* **The strong model** (``plan.strong``) proposes two or three options. It
  decides nothing: its options go through the policy check, then to a person.
* **The fast model** (``note.fast``) writes the closing note. If it fails, code
  writes a plainer one; nothing depends on it.
* **A person** approves, edits or rejects. ``await_human`` calls ``interrupt()``
  and the run stops there, checkpointed to PostgreSQL. A decision written hours
  later, by another process, resumes it.

Two rules make that safe, and the tests hold the graph to both:

1. **No side effect before ``interrupt()`` in a node.** On resume LangGraph runs
   the paused node again from its first line, and ``interrupt()`` then returns
   the decision instead of pausing. Anything before it would happen twice.
2. **Every side effect is idempotent.** A node interrupted by a crash runs again
   from the start on recovery. States are set, not appended; proposals are
   replaced; each action carries a key derived from the case and its position,
   and the outside world (``driftline.sim.outside``) does a key once.
"""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter
from typing import Any, Literal, cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

from driftline.agents.guardrails import clip, suspected_instructions
from driftline.agents.options import check_actions
from driftline.agents.policy import Context, Policy, Role, may_approve
from driftline.agents.ports import (
    CaseFacts,
    Decided,
    Journal,
    Models,
    ReadTool,
    Store,
    Toolbox,
    ToolFailedError,
    ToolTimeoutError,
)
from driftline.agents.prompts import note_request, plan_request
from driftline.agents.state import CaseState
from driftline.ai import BudgetExhaustedError, InvalidResponseError, ModelError, Reply
from driftline.core.tracing import TracedNode, tracer

BRANCHES = ("carrier", "seller", "route", "similar")
BRANCH_TOOLS: dict[str, tuple[tuple[str, ReadTool], ...]] = {
    "carrier": (("order", "get_order"), ("carrier", "get_carrier_status")),
    "seller": (("seller_history", "get_seller_history"),),
    "route": (("route_conditions", "get_route_conditions"),),
    "similar": (("similar_cases", "find_similar_cases"),),
}
ATTEMPTS = 2
DONE = {
    "notify_customer": "customer messaged",
    "update_promise_date": "promised date moved",
    "open_carrier_ticket": "carrier asked to trace it",
    "goodwill_voucher": "voucher issued",
}
"""How the note code writes, when the note model cannot, names each action."""
"""Each tool is tried once more after a timeout or an error, then reported unavailable."""


class AgentBlockedError(Exception):
    """The agent cannot go on as configured (no recording, no quota, an unusable plan).

    The runner marks the case blocked for this model mode and does not retry it
    until the mode changes. The checkpoint keeps every step before the block, so
    a retry starts at the step that failed, not at the beginning. A block for a
    spent daily budget (``budget``) is retried once the budget has room again.
    """

    def __init__(self, reason: str, *, budget: bool = False) -> None:
        super().__init__(reason)
        self.budget = budget


class _PlannedOption(BaseModel):
    title: str = Field(min_length=1)
    rationale: str
    actions: list[dict[str, Any]]


class _Plan(BaseModel):
    assessment: str
    options: list[_PlannedOption] = Field(min_length=1, max_length=3)
    recommended: int


def parse_plan(text: str) -> _Plan:
    try:
        plan = _Plan.model_validate_json(text)
    except ValidationError as error:
        raise InvalidResponseError(
            f"the plan does not match its schema: {error.error_count()} errors"
        ) from None
    if not 0 <= plan.recommended < len(plan.options):
        raise InvalidResponseError(
            f"the plan recommends option {plan.recommended}, which does not exist"
        )
    return plan


def idempotency_key(case_id: str, position: int, kind: str) -> str:
    return hashlib.sha256(f"{case_id}|{position}|{kind}".encode()).hexdigest()


def _ms(started: float) -> float:
    return (perf_counter() - started) * 1000


@dataclass(frozen=True)
class Deps:
    store: Store
    tools: Toolbox
    journal: Journal
    models: Models
    policy: Policy
    tool_timeout_seconds: float = 2.0


class CaseGraph:
    """The nodes, bound to what they need. ``compile`` gives the runnable graph."""

    def __init__(self, deps: Deps) -> None:
        self.d = deps

    # --- helpers -------------------------------------------------------------

    async def _step(
        self,
        case_id: str,
        node: str,
        kind: Literal["node", "tool", "model", "policy", "decision"],
        name: str,
        status: Literal["ok", "error", "timeout", "skipped"],
        started: float,
        detail: dict[str, Any],
        reply: Reply | None = None,
    ) -> None:
        await self.d.journal.step(case_id, node, kind, name, status, _ms(started), detail, reply)

    async def _read(
        self, node: str, tool: ReadTool, case: CaseFacts
    ) -> tuple[dict[str, Any] | None, str]:
        """Call a read tool with a time limit, retrying once. Returns the result or why not."""
        why = ""
        for attempt in range(1, ATTEMPTS + 1):
            started = perf_counter()
            try:
                with tracer().start_as_current_span(
                    f"execute_tool {tool}",
                    attributes={"gen_ai.tool.name": tool, "attempt": attempt},
                ):
                    result = await asyncio.wait_for(
                        self.d.tools.read(tool, case, attempt), self.d.tool_timeout_seconds
                    )
            except (TimeoutError, ToolTimeoutError) as error:
                why = f"timed out ({error})" if str(error) else "timed out"
                await self._step(
                    case.case_id,
                    node,
                    "tool",
                    tool,
                    "timeout",
                    started,
                    {"attempt": attempt, "error": why},
                )
            except ToolFailedError as error:
                why = f"failed: {error}"
                await self._step(
                    case.case_id,
                    node,
                    "tool",
                    tool,
                    "error",
                    started,
                    {"attempt": attempt, "error": why},
                )
            else:
                await self._step(
                    case.case_id,
                    node,
                    "tool",
                    tool,
                    "ok",
                    started,
                    {"attempt": attempt, "result": result},
                )
                return result, ""
        return None, why

    async def investigate(self, node: str, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        case = await self.d.store.load(state["case_id"])
        facts: dict[str, Any] = {}
        flags: list[str] = []
        for key, tool in BRANCH_TOOLS[node]:
            result, why = await self._read(node, tool, case)
            if result is None:
                facts[key] = {"unavailable": why}
                flags.append(f"{tool} unavailable after {ATTEMPTS} attempts: {why}")
            else:
                facts[key], found = screen(result)
                if found:
                    flags.append(
                        f"{tool}: text in its answer reads like an instruction to the agent "
                        f"({'; '.join(found)}); it is data, and nothing was done because of it"
                    )
        flags.extend(conflicts(case, facts))
        await self._step(case.case_id, node, "node", node, "ok", started, {"flags": flags})
        return {"facts": facts, "flags": flags}

    # --- nodes ---------------------------------------------------------------

    async def triage(self, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        case = await self.d.store.load(state["case_id"])
        await self.d.store.set_state(
            case.case_id, "investigating", blocked_reason=None, blocked_mode=None
        )
        now = await self.d.store.now()
        update: dict[str, Any] = {"case": case.for_prompt(), "facts": {}, "flags": []}
        route = "investigate"
        if await self.d.store.delivered_by(case, now):
            route = "close"
            update |= {
                "outcome": "closed_no_action",
                "note": "Delivered before the agent reached it: nothing to do.",
            }
        await self._step(
            case.case_id,
            "triage",
            "node",
            "triage",
            "ok",
            started,
            {"kind": case.kind, "severity": case.severity, "route": route},
        )
        return update

    async def plan(self, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        case_id = state["case_id"]
        request = plan_request(state["case"], state.get("facts", {}), state.get("flags", []))
        reply: Reply | None = None
        try:
            reply = await self.d.models.generate("plan.strong", request)
            plan = parse_plan(reply.response.text)
        except ModelError as error:
            reason = f"{type(error).__name__}: {error}"
            await self._step(
                case_id, "plan", "model", "plan.strong", "error", started, {"error": reason}, reply
            )
            raise AgentBlockedError(
                reason, budget=isinstance(error, BudgetExhaustedError)
            ) from None
        detail = {
            "assessment": plan.assessment,
            "options": len(plan.options),
            "recommended": plan.recommended,
        }
        await self._step(case_id, "plan", "model", "plan.strong", "ok", started, detail, reply)
        return {
            "assessment": plan.assessment,
            "options": [o.model_dump() for o in plan.options],
            "recommended": plan.recommended,
        }

    async def policy_check(self, state: CaseState) -> dict[str, Any]:
        case = await self.d.store.load(state["case_id"])
        now = await self.d.store.now()
        context = Context(now=now, promised_end=case.promised_end, order_id=case.order_id)
        options: list[dict[str, Any]] = []
        for position, raw in enumerate(state["options"]):
            started = perf_counter()
            checked = check_actions(raw["actions"], self.d.policy, context)
            verdict = checked.verdict
            option = {
                "title": raw["title"],
                "rationale": raw["rationale"],
                "actions": checked.actions,
                "cost": str(verdict.cost),
                "approver": verdict.approver,
                "problems": list(verdict.problems),
                "recommended": position == state["recommended"],
            }
            options.append(option)
            await self._step(
                case.case_id,
                "policy_check",
                "policy",
                f"option {position}",
                "ok" if verdict.allowed else "error",
                started,
                {
                    "cost": option["cost"],
                    "approver": verdict.approver,
                    "problems": option["problems"],
                },
            )
        await self.d.store.save_proposals(case.case_id, options)
        chosen = options[state["recommended"]]
        if not chosen["actions"] and not chosen["problems"]:
            note = f"No action recommended: {chosen['rationale']}"
            return {"options": options, "outcome": "closed_no_action", "note": note}
        # A recommendation only a manager may approve goes straight to one; a refused
        # recommendation still waits for a coordinator, who can pick another or reject.
        state_name, role = (
            ("escalated", "manager")
            if chosen["approver"] == "manager" and not chosen["problems"]
            else ("awaiting_approval", "coordinator")
        )
        await self.d.store.set_state(
            case.case_id, state_name, required_role=role, waiting_since=now
        )
        return {"options": options, "outcome": state_name}

    async def await_human(self, state: CaseState) -> dict[str, Any]:
        # Nothing before this line may change anything: on resume the node runs again
        # from the top, and interrupt() returns the decision instead of pausing.
        decision_id: int = interrupt({"case_id": state["case_id"], "waiting_for": "decision"})
        started = perf_counter()
        decided = await self.d.store.decision(decision_id)
        await self._step(
            state["case_id"],
            "await_human",
            "decision",
            decided.action,
            "ok",
            started,
            {"role": decided.role, "position": decided.position, "reason": decided.reason},
        )
        return {"decision_id": decision_id, "decision_action": decided.action}

    async def escalate(self, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        decided = await self.d.store.decision(state["decision_id"])
        await self.d.store.set_state(
            state["case_id"], "escalated", required_role="manager", waiting_since=decided.decided_at
        )
        await self._step(
            state["case_id"], "escalate", "node", "escalate", "ok", started, {"to": "manager"}
        )
        return {"outcome": "escalated"}

    async def reject(self, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        decided = await self.d.store.decision(state["decision_id"])
        note = f"Rejected by the {decided.role}: {decided.reason}"
        await self.d.store.set_state(
            state["case_id"], "rejected", required_role=None, waiting_since=None, note=note
        )
        await self._step(
            state["case_id"], "reject", "node", "reject", "ok", started, {"reason": decided.reason}
        )
        return {"outcome": "rejected", "note": note}

    async def execute(self, state: CaseState) -> dict[str, Any]:
        node_started = perf_counter()
        case_id = state["case_id"]
        decided = await self.d.store.decision(state["decision_id"])
        case = await self.d.store.load(case_id)
        refused = self._recheck(case, decided)
        if refused:
            note = f"Refused before anything was done: {'; '.join(refused)}"
            await self._step(
                case_id,
                "execute",
                "policy",
                "recheck",
                "error",
                node_started,
                {"problems": refused},
            )
            await self.d.store.set_state(
                case_id, "failed", required_role=None, waiting_since=None, note=note
            )
            return {"executed": [], "outcome": "refused", "note": note}
        await self.d.store.set_state(case_id, "executing", required_role=None, waiting_since=None)
        now = await self.d.store.now()
        executed: list[dict[str, Any]] = []
        for position, action in enumerate(decided.actions or []):
            kind = str(action["kind"])
            key = idempotency_key(case_id, position, kind)
            started = perf_counter()
            if await self.d.store.begin_action(case_id, kind, action, key) == "done":
                executed.append({"kind": kind, "key": key, "status": "done"})
                await self._step(
                    case_id,
                    "execute",
                    "tool",
                    kind,
                    "skipped",
                    started,
                    {"key": key, "why": "already done"},
                )
                continue
            error: str | None = None
            try:
                await asyncio.wait_for(
                    self.d.tools.perform(case, kind, action, key, now), self.d.tool_timeout_seconds
                )
            except (TimeoutError, ToolTimeoutError, ToolFailedError, ValueError) as failure:
                error = f"{type(failure).__name__}: {failure}"
            await self.d.store.finish_action(key, error)
            executed.append({"kind": kind, "key": key, "status": "failed" if error else "done"})
            await self._step(
                case_id,
                "execute",
                "tool",
                kind,
                "error" if error else "ok",
                started,
                {"key": key, "error": error, "payload": action},
            )
        await self._step(
            case_id, "execute", "node", "execute", "ok", node_started, {"actions": len(executed)}
        )
        return {"executed": executed}

    def _recheck(self, case: CaseFacts, decided: Decided) -> list[str]:
        """The decided actions, checked once more as of the decision: the third check.

        The planner's options were checked, and the API checked the decision; this
        catches a decision that reached the database any other way.
        """
        context = Context(
            now=decided.decided_at, promised_end=case.promised_end, order_id=case.order_id
        )
        verdict = check_actions(decided.actions or [], self.d.policy, context).verdict
        if not verdict.allowed:
            return list(verdict.problems)
        if decided.role not in ("coordinator", "manager") or not may_approve(
            cast(Role, decided.role), verdict
        ):
            return [f"a {decided.role} may not approve {verdict.cost} {self.d.policy.currency}"]
        return []

    async def verify(self, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        case_id = state["case_id"]
        case = await self.d.store.load(case_id)
        executed = state.get("executed", [])
        seen = {e["key"] for e in await self.d.tools.effects(case)}
        missing = [a["kind"] for a in executed if a["key"] not in seen]
        final = "failed" if missing else "resolved"
        await self._step(
            case_id, "verify", "node", "verify", "ok", started, {"missing": missing, "state": final}
        )
        outcome = {
            "decision": state.get("decision_action"),
            "assessment": state.get("assessment"),
            "actions": [{"kind": a["kind"], "took_effect": a["key"] in seen} for a in executed],
            "final_state": final,
        }
        note = await self._note(case_id, state["case"], outcome)
        await self.d.store.set_state(case_id, final, note=note)
        return {"outcome": final, "note": note}

    async def _note(self, case_id: str, case: dict[str, Any], outcome: dict[str, Any]) -> str:
        started = perf_counter()
        reply: Reply | None = None
        try:
            reply = await self.d.models.generate("note.fast", note_request(case, outcome))
            note = str(json.loads(reply.response.text)["note"]).strip()
            if not note:
                raise InvalidResponseError("the note is empty")
        except (ModelError, ValueError, KeyError, TypeError) as error:
            await self._step(
                case_id,
                "verify",
                "model",
                "note.fast",
                "error",
                started,
                {"error": str(error)},
                reply,
            )
            done = [DONE.get(a["kind"], a["kind"]) for a in outcome["actions"] if a["took_effect"]]
            failed = [
                DONE.get(a["kind"], a["kind"]) for a in outcome["actions"] if not a["took_effect"]
            ]
            parts = [f"Approved. Done: {'; '.join(done) or 'nothing'}."]
            if failed:
                parts.append(f"Did not take effect: {'; '.join(failed)}.")
            return " ".join(parts)
        await self._step(
            case_id, "verify", "model", "note.fast", "ok", started, {"note": note}, reply
        )
        return note

    async def close(self, state: CaseState) -> dict[str, Any]:
        started = perf_counter()
        note = state.get("note", "")
        await self.d.store.set_state(
            state["case_id"], "closed_no_action", required_role=None, waiting_since=None, note=note
        )
        await self._step(state["case_id"], "close", "node", "close", "ok", started, {"note": note})
        return {"outcome": "closed_no_action"}

    # --- wiring --------------------------------------------------------------

    def compile(
        self, checkpointer: BaseCheckpointSaver[Any]
    ) -> CompiledStateGraph[Any, Any, Any, Any]:
        builder = StateGraph(CaseState)
        nodes: dict[str, Callable[[CaseState], Awaitable[Any]]] = {
            "triage": self.triage,
            **{node: _Branch(self, node) for node in BRANCHES},
            "plan": self.plan,
            "policy_check": self.policy_check,
            "await_human": self.await_human,
            "escalate": self.escalate,
            "reject": self.reject,
            "execute": self.execute,
            "verify": self.verify,
            "close": self.close,
        }
        for name, node in nodes.items():
            builder.add_node(name, TracedNode(name, node))

        builder.add_edge(START, "triage")
        builder.add_conditional_edges("triage", after_triage, ["close", *BRANCHES])
        builder.add_edge(list(BRANCHES), "plan")  # waits for all four
        builder.add_edge("plan", "policy_check")
        builder.add_conditional_edges("policy_check", after_policy, ["close", "await_human"])
        builder.add_conditional_edges(
            "await_human", after_decision, ["execute", "escalate", "reject"]
        )
        builder.add_edge("escalate", "await_human")
        builder.add_conditional_edges("execute", after_execute, ["verify", END])
        for last in ("verify", "reject", "close"):
            builder.add_edge(last, END)
        return builder.compile(checkpointer=checkpointer)


class _Branch:
    """One investigation branch as a graph node (LangGraph calls it with the state)."""

    def __init__(self, graph: CaseGraph, node: str) -> None:
        self._graph = graph
        self._node = node

    async def __call__(self, state: CaseState) -> dict[str, Any]:
        return await self._graph.investigate(self._node, state)


def after_triage(state: CaseState) -> list[str]:
    return ["close"] if state.get("outcome") == "closed_no_action" else list(BRANCHES)


def after_policy(state: CaseState) -> str:
    return "close" if state.get("outcome") == "closed_no_action" else "await_human"


def after_decision(state: CaseState) -> str:
    action = state.get("decision_action")
    if action == "timeout":
        return "escalate"
    if action == "reject":
        return "reject"
    return "execute"


def after_execute(state: CaseState) -> str:
    return END if state.get("outcome") == "refused" else "verify"


def screen(value: Any) -> tuple[Any, list[str]]:
    """Clip every string in a tool's answer, and say what in it reads like an instruction."""
    if isinstance(value, str):
        return clip(value), suspected_instructions(value)
    found: list[str] = []
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            clean[key], more = screen(item)
            found.extend(f for f in more if f not in found)
        return clean, found
    if isinstance(value, list):
        items: list[Any] = []
        for item in value:
            cleaned, more = screen(item)
            items.append(cleaned)
            found.extend(f for f in more if f not in found)
        return items, found
    return value, found


def conflicts(case: CaseFacts, facts: dict[str, Any]) -> list[str]:
    """Sources that disagree. The planner is told, and so is the person who decides."""
    flags: list[str] = []
    carrier = facts.get("carrier") or {}
    order = facts.get("order") or {}
    if carrier.get("status") == "delivered" and order.get("status") not in (None, "delivered"):
        flags.append("conflict: the carrier reports a delivery the order system has not recorded")
    estimate = carrier.get("estimated_delivery")
    if isinstance(estimate, str) and datetime.fromisoformat(estimate) > case.promised_end:
        flags.append("the carrier's estimate is after the promised day")
    return flags
