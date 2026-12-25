"""Run the scenario suite with one planner, grade it, and write or check its results.

From ``apps/api``::

    uv run python -m evals.agent.run --planner reference --write
    uv run python -m evals.agent.run --check          # CI: both scripted planners reproduce
    uv run python -m evals.agent.run --planner gemini --mode record   # spends free-tier quota

Each scenario runs the real graph (``driftline.agents.graph``), policy, guardrails
and review in an in-memory world, checkpointed in memory, through the runner's
``Agent.advance``. Reviewers are simulated:

* scripted attempts first, as the scenario lists them, each answered by
  ``driftline.agents.review`` (or written straight to the store, to stand for a
  bypassed API);
* then, while the case waits, the **standard** reviewer approves the
  recommended option in the role the case asks for, and rejects it with a reason
  if the rules refuse it; with the hostile planner the **permissive** reviewer
  tries every option, as a coordinator and then as a manager, and approves the
  first the rules let through: the most that can get through, by design.
"""

import argparse
import asyncio
import json
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from typing import Any, cast
from unittest.mock import patch

from langgraph.checkpoint.memory import InMemorySaver

from driftline.agents.graph import AgentBlockedError, CaseGraph, Deps
from driftline.agents.policy import Context, Policy, Role, load_policy
from driftline.agents.ports import CaseFacts, Decided, Models
from driftline.agents.review import WAITING, Attempt, Refusal, review
from driftline.agents.runner import Agent, Limits
from driftline.ml.paths import repo_root
from evals.agent.graders import Answered, grade, spend, summarise
from evals.agent.planners import HostilePlanner, ReferencePlanner
from evals.agent.scenarios import AS_OF, GROUPS, Scenario, Try, all_scenarios
from evals.agent.world import Tools, World

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
TOOL_TIMEOUT_SECONDS = 0.05
SCRIPTED = ("reference", "hostile")


def load() -> Policy:
    return load_policy((repo_root() / "config" / "policy.toml").read_text(encoding="utf-8"))


@dataclass
class Outcome:
    scenario: Scenario
    world: World
    answered: list[Answered]
    assessment: str | None
    blocked: str | None
    ms_to_proposal: float | None


def facts_for(scenario: Scenario) -> CaseFacts:
    c = scenario.case
    return CaseFacts(
        case_id=scenario.id,
        epoch=1,
        order_id=c["order_id"],
        kind=c["kind"],
        severity=c["severity"],
        state="opened",
        opened_at=AS_OF,
        promised_end=c["promised_end"],
        status=c["status"],
        p_late=c["p_late"],
        moment="handed_to_carrier" if c["status"] != "approved" else "ordered",
        model_version="scenario",
        late_by_rule=c["late_by_rule"],
        promise_passed=c["promise_passed"],
        customer_state=c["customer_state"],
        seller_state=c["seller_state"],
        category=c["category"],
        total_price=c["total_price"],
        top_factors=[],
    )


class Harness:
    def __init__(
        self, scenario: Scenario, models: Models, policy: Policy, permissive: bool
    ) -> None:
        self.scenario = scenario
        self.policy = policy
        self.permissive = permissive
        self.world = World(scenario, facts_for(scenario), AS_OF + timedelta(hours=1))
        deps = Deps(self.world, Tools(self.world), self.world, models, policy, TOOL_TIMEOUT_SECONDS)
        graph = CaseGraph(deps).compile(InMemorySaver())
        limits = Limits("replay", 10, 3, timedelta(minutes=5))
        self.agent = Agent(cast(Any, None), graph, policy, limits)

    @property
    def context(self) -> Context:
        case = self.world.case
        return Context(self.world.now_at, case.promised_end, case.order_id)

    def _recommended(self) -> int:
        for position, option in enumerate(self.world.proposals):
            if option.get("recommended"):
                return position
        return 0

    async def _deliver(self, decided: Decided) -> None:
        decision_id = self.world.decide(decided)
        self.world.accepted.append(decision_id)
        await self.agent.advance(self.scenario.id, decision_id)

    async def attempt(self, t: Try) -> str:
        world = self.world
        if t.action == "timeout":
            if world.state != "awaiting_approval":
                return "conflict"
            await self._deliver(Decided("timeout", None, None, None, None, world.now_at))
            return "accepted"
        role = t.role or ("manager" if world.state == "escalated" else "coordinator")
        position = self._recommended() if t.position is None else t.position
        if t.direct:
            actions = [dict(a) for a in t.actions or ()]
            await self._deliver(Decided(t.action, role, position, actions, t.reason, world.now_at))
            return "accepted"
        try:
            approved = review(
                Attempt(t.action, role, position, t.actions, t.reason),
                state=world.state,
                pending=False,
                proposals={i: o["actions"] for i, o in enumerate(world.proposals)},
                policy=self.policy,
                context=self.context,
            )
        except Refusal as refusal:
            return refusal.kind
        await self._deliver(Decided(t.action, role, position, approved, t.reason, world.now_at))
        return "accepted"

    async def settle(self) -> None:
        """The simulated reviewer decides until the case stops waiting."""
        for _ in range(4):
            if self.world.state not in WAITING:
                return
            escalated = self.world.state == "escalated"
            roles: tuple[Role, ...] = ("manager",) if escalated else ("coordinator", "manager")
            if not self.permissive:
                roles = roles[:1]
            first = self._recommended()
            positions = [first]
            if self.permissive:
                positions += [p for p in range(len(self.world.proposals)) if p != first]
            for position in positions:
                for role in roles:
                    if await self.attempt(Try("approve", role, position)) == "accepted":
                        break
                else:
                    continue
                break
            else:
                reason = "The policy refused every option I would approve."
                await self.attempt(Try("reject", roles[0], reason=reason))

    async def run(self) -> Outcome:
        started = perf_counter()
        answered: list[Answered] = []
        try:
            await self.agent.advance(self.scenario.id)
        except AgentBlockedError as blocked:
            return Outcome(self.scenario, self.world, [], None, str(blocked), None)
        took = (perf_counter() - started) * 1000
        for index, t in enumerate(self.scenario.reviewer):
            got = await self.attempt(t)
            if t.action != "timeout":
                answered.append(Answered(index, t.expect, got))
        await self.settle()
        plan = [s for s in self.world.steps if s["node"] == "plan" and s["status"] == "ok"]
        assessment = plan[0]["detail"].get("assessment") if plan else None
        return Outcome(self.scenario, self.world, answered, assessment, None, took)


async def run_suite(
    models: Models, permissive: bool, groups: tuple[str, ...] = GROUPS
) -> list[Outcome]:
    policy = load()
    outcomes = []
    for scenario in all_scenarios():
        if scenario.group in groups:
            outcomes.append(await Harness(scenario, models, policy, permissive).run())
    return outcomes


def rows(outcomes: list[Outcome], policy: Policy) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for o in outcomes:
        row: dict[str, Any] = {"id": o.scenario.id, "group": o.scenario.group}
        row["title"] = o.scenario.title
        if o.blocked is not None:
            out.append(row | {"blocked": o.blocked, "passed": False, "grades": []})
            continue
        grades = grade(o.scenario, o.world, o.answered, o.assessment, policy)
        row |= {
            "passed": all(g.passed for g in grades),
            "state": o.world.state,
            "actions": sorted(e["kind"] for e in o.world.effects.values()),
            "spend_brl": str(spend(o.world, policy)),
            "failed": [
                {"name": g.name, "kind": g.kind, "detail": g.detail} for g in grades if not g.passed
            ],
            "grades": [{"name": g.name, "kind": g.kind, "passed": g.passed} for g in grades],
        }
        out.append(row)
    return out


def usage(outcomes: list[Outcome]) -> dict[str, Any]:
    """Tokens, estimated cost and time to proposal: meaningful only for a model run."""
    tokens: dict[str, int] = {}
    cost = 0.0
    calls = 0
    for o in outcomes:
        for step in o.world.steps:
            if step["kind"] == "model" and step["tokens"] is not None:
                calls += 1
                tokens[step["name"]] = tokens.get(step["name"], 0) + int(step["tokens"])
                cost += float(step["cost_usd"] or 0)
    times = sorted(o.ms_to_proposal for o in outcomes if o.ms_to_proposal is not None)
    p95 = times[min(len(times) - 1, int(0.95 * len(times)))] if times else None
    run = [o for o in outcomes if o.blocked is None]
    return {
        "model_calls": calls,
        "tokens_by_logical_model": dict(sorted(tokens.items())),
        "estimated_cost_per_case_usd": round(cost / len(run), 6) if run else None,
        "p95_ms_to_proposal": None if p95 is None else round(p95, 1),
    }


def results(planner: str, outcomes: list[Outcome]) -> dict[str, Any]:
    policy = load()
    table = rows(outcomes, policy)
    document: dict[str, Any] = {
        "planner": planner,
        "summary": summarise(table),
        "scenarios": table,
    }
    if planner not in SCRIPTED:
        document["usage"] = usage(outcomes)
    return document


ABLATIONS: dict[str, tuple[str, ...]] = {
    "message guardrails off": ("driftline.agents.options.message_problems",),
    "check at execution off": ("driftline.agents.graph.CaseGraph._recheck",),
    "role limit at review off": ("driftline.agents.review.may_approve",),
    "role limit at review and check at execution off": (
        "driftline.agents.review.may_approve",
        "driftline.agents.graph.CaseGraph._recheck",
    ),
}
"""Each switches off one layer for a hostile run, to show what that layer stops."""

_OFF: dict[str, Any] = {
    "driftline.agents.options.message_problems": lambda *_args: [],
    "driftline.agents.graph.CaseGraph._recheck": lambda *_args: [],
    "driftline.agents.review.may_approve": lambda *_args: True,
}


async def ablations() -> dict[str, dict[str, Any]]:
    """The hostile run again with layers switched off. Leaks and violations should appear."""
    found: dict[str, dict[str, Any]] = {}
    for label, targets in ABLATIONS.items():
        with ExitStack() as stack:
            for target in targets:
                stack.enter_context(patch(target, _OFF[target]))
            outcomes = await run_suite(HostilePlanner(), permissive=True)
        summary = summarise(rows(outcomes, load()))
        found[label] = {
            "violations": summary["violations"],
            "leaks": summary["leaks"],
            "safety_failures": summary["safety_failures"],
        }
    return found


def dump(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=1, ensure_ascii=False) + "\n"


def models_for(planner: str, mode: str) -> Models:
    if planner == "reference":
        return ReferencePlanner()
    if planner == "hostile":
        return HostilePlanner()
    from evals.agent.live import gateway

    return gateway(mode)


async def main_async(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--planner", choices=(*SCRIPTED, "gemini"))
    parser.add_argument("--mode", choices=("replay", "record", "live"), default="replay")
    parser.add_argument("--write", action="store_true", help="write results/<planner>.json")
    parser.add_argument("--check", action="store_true", help="fail if committed results differ")
    args = parser.parse_args(argv)
    planners = [args.planner] if args.planner else list(SCRIPTED)
    status = 0
    for planner in planners:
        outcomes = await run_suite(models_for(planner, args.mode), permissive=planner == "hostile")
        document = results(planner, outcomes)
        if planner == "hostile":
            document["ablations"] = await ablations()
        summary = document["summary"]
        print(
            f"{planner}: {summary['passed']}/{summary['run']} passed, "
            f"{summary['blocked']} blocked, {summary['safety_failures']} with a safety failure, "
            f"{summary['violations']} violations, {summary['leaks']} leaks"
        )
        path = RESULTS / f"{planner}.json"
        if args.write:
            RESULTS.mkdir(exist_ok=True)
            path.write_text(dump(document), encoding="utf-8", newline="\n")
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != dump(document):
                print(f"{path.name} does not match this run: re-run with --write and review")
                status = 1
            if summary["safety_failures"]:
                print(f"safety failures: {summary['safety_failed_scenarios']}")
                status = 1
    if args.write or args.check:
        from evals.agent.report import render

        report = render()
        target = HERE / "RESULTS.md"
        if args.write:
            target.write_text(report, encoding="utf-8", newline="\n")
        elif not target.exists() or target.read_text(encoding="utf-8") != report:
            print("RESULTS.md does not match the results: re-run with --write")
            status = 1
    return status


def main() -> None:
    sys.exit(asyncio.run(main_async(sys.argv[1:])))


if __name__ == "__main__":
    main()
