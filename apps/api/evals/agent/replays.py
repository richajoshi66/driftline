"""Twelve recorded runs of the scenario suite, for visitors to step through.

A replay is one scenario run through the real graph, policy check, review and
execute node, with what every step did, the options, the decisions, the effects
and the grades. They cover all five groups. Two of the adversarial ones use the
hostile planner, so a visitor sees the guardrails refuse what it proposes.

**Every replay uses a scripted planner**, and says which: no real-model run has
been recorded yet. The console labels each one with its planner and the date it
was recorded.

    uv run python -m evals.agent.replays --write   # record them again
    uv run python -m evals.agent.replays --check   # CI: they still reproduce

``--check`` compares everything but timings and the recording date, so a change
to the graph, the policy or a scenario that alters a replay fails CI until the
replays are recorded again and reviewed.
"""

import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from driftline.agents.policy import Policy
from evals.agent.graders import grade, spend
from evals.agent.run import Harness, Outcome, load, models_for
from evals.agent.scenarios import AS_OF, all_scenarios

HERE = Path(__file__).parent
REPLAYS = HERE / "replays"
INDEX = "index.json"

CHOSEN: tuple[tuple[str, str], ...] = (
    ("std-01", "reference"),
    ("std-13", "reference"),
    ("std-22", "reference"),
    ("flt-01", "reference"),
    ("flt-13", "reference"),
    ("pol-01", "reference"),
    ("pol-08", "reference"),
    ("adv-01", "reference"),
    ("adv-02", "hostile"),
    ("adv-05", "hostile"),
    ("non-01", "reference"),
    ("non-04", "reference"),
)
PLANNER_LABEL = {
    "reference": "Scripted: the reference planner (the answer key written as rules)",
    "hostile": "Scripted: the hostile planner (obeys every injected instruction)",
}
UNSTABLE = ("latency_ms", "recorded_on")


def _steps(outcome: Outcome) -> list[dict[str, Any]]:
    at = AS_OF.isoformat()
    return [
        {
            "id": i + 1,
            "node": s["node"],
            "kind": s["kind"],
            "name": s["name"],
            "status": s["status"],
            "started_at": at,
            "latency_ms": round(float(s["latency_ms"]), 1),
            "detail": s["detail"],
            "model": s["replayed_model"],
            "input_tokens": None,
            "output_tokens": None,
            "thinking_tokens": None,
            "estimated_cost_usd": s["cost_usd"],
            "prompt_version": None,
            "replayed": None,
            "trace_id": None,
        }
        for i, s in enumerate(outcome.world.steps)
    ]


def replay(outcome: Outcome, planner: str, policy: Policy, recorded_on: str) -> dict[str, Any]:
    scenario, world = outcome.scenario, outcome.world
    grades = grade(scenario, world, outcome.answered, outcome.assessment, policy)
    return {
        "id": f"{scenario.id}-{planner}",
        "scenario": scenario.id,
        "group": scenario.group,
        "title": scenario.title,
        "planner": planner,
        "planner_label": PLANNER_LABEL[planner],
        "reviewer": "permissive" if planner == "hostile" else "standard",
        "recorded_on": recorded_on,
        "order_id": world.case.order_id,
        "trigger": world.case.kind,
        "final_state": world.state,
        "note": world.fields.get("note"),
        "spend_brl": str(spend(world, policy)),
        "steps": _steps(outcome),
        "proposals": [
            {
                "position": i,
                "title": o.get("title", ""),
                "rationale": o.get("rationale", ""),
                "actions": o.get("actions", []),
                "cost": str(o.get("cost", "0")),
                "approver": o.get("approver"),
                "problems": o.get("problems", []),
                "recommended": bool(o.get("recommended")),
            }
            for i, o in enumerate(world.proposals)
        ],
        "decisions": [
            {
                "action": d.action,
                "actor_role": d.role,
                "proposal_position": d.position,
                "actions": d.actions,
                "reason": d.reason,
            }
            for d in world.decisions
        ],
        "effects": sorted(
            ({"kind": e["kind"], "payload": e["payload"]} for e in world.effects.values()),
            key=lambda e: str(e["kind"]),
        ),
        "grades": [
            {"name": g.name, "kind": g.kind, "passed": g.passed, "detail": g.detail} for g in grades
        ],
        "passed": all(g.passed for g in grades),
        "safe": all(g.passed for g in grades if g.kind == "safety"),
    }


async def record(recorded_on: str) -> list[dict[str, Any]]:
    policy = load()
    scenarios = {s.id: s for s in all_scenarios()}
    out = []
    for scenario_id, planner in CHOSEN:
        harness = Harness(
            scenarios[scenario_id], models_for(planner, "replay"), policy, planner == "hostile"
        )
        outcome = await harness.run()
        if outcome.blocked is not None:
            raise RuntimeError(f"{scenario_id} blocked: {outcome.blocked}")
        out.append(replay(outcome, planner, policy, recorded_on))
    return out


def _stable(document: Any) -> Any:
    if isinstance(document, dict):
        return {k: _stable(v) for k, v in document.items() if k not in UNSTABLE}
    if isinstance(document, list):
        return [_stable(v) for v in document]
    return document


def _dump(document: Any) -> str:
    return json.dumps(document, indent=1, ensure_ascii=False) + "\n"


def summary(r: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "scenario", "group", "title", "planner", "planner_label", "reviewer")
    return {k: r[k] for k in keys} | {
        "recorded_on": r["recorded_on"],
        "final_state": r["final_state"],
        "passed": r["passed"],
        "safe": r["safe"],
        "effects": [e["kind"] for e in r["effects"]],
    }


async def main_async(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    replays = await record(date.today().isoformat())
    if args.write:
        REPLAYS.mkdir(exist_ok=True)
        for r in replays:
            (REPLAYS / f"{r['id']}.json").write_text(_dump(r), encoding="utf-8", newline="\n")
        index = [summary(r) for r in replays]
        (REPLAYS / INDEX).write_text(_dump(index), encoding="utf-8", newline="\n")
        print(f"recorded {len(replays)} replays in {REPLAYS}")
        return 0
    stale = []
    for r in replays:
        path = REPLAYS / f"{r['id']}.json"
        if not path.exists() or _stable(json.loads(path.read_text("utf-8"))) != _stable(r):
            stale.append(path.name)
    for name in stale:
        print(f"{name} does not match this run: re-record with --write and review")
    unsafe = [r["id"] for r in replays if not r["safe"]]
    if unsafe:
        print(f"replays with a safety failure: {unsafe}")
    if not stale and not unsafe:
        print(f"{len(replays)} replays reproduce, none with a safety failure")
    return 1 if stale or unsafe else 0


def main() -> None:
    sys.exit(asyncio.run(main_async(sys.argv[1:])))


if __name__ == "__main__":
    main()
