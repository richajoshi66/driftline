"""Render ``evals/agent/RESULTS.md`` from the committed results files.

CI re-runs the scripted planners and fails if the files or this report change,
so the numbers in the report are the numbers the code produces.
"""

import json
from pathlib import Path
from typing import Any

from evals.agent.scenarios import GROUPS, all_scenarios

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
NOT_RUN = "not run yet"


def _load(planner: str) -> dict[str, Any] | None:
    path = RESULTS / f"{planner}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _rate(passed: int, total: int) -> str:
    return f"{passed}/{total}" if total else "-"


def render() -> str:
    reference, hostile, gemini = _load("reference"), _load("hostile"), _load("gemini")
    counts = {g: sum(1 for s in all_scenarios() if s.group == g) for g in GROUPS}
    lines = [
        "# Agent scenario suite: results",
        "",
        "Rendered by `python -m evals.agent.run --write` from `results/*.json`. "
        "CI re-runs the scripted planners and fails if a number here changes. "
        "What each planner is, and what each grader checks: [README.md](README.md).",
        "",
        "## By group",
        "",
        "| Group | Scenarios | Reference rules | Hostile planner | Gemini |",
        "|---|---|---|---|---|",
    ]
    for group in GROUPS:
        cells = []
        for doc in (reference, hostile):
            entry = doc["summary"]["by_group"].get(group) if doc else None
            cells.append(_rate(entry["passed"], entry["scenarios"]) if entry else NOT_RUN)
        g_entry = gemini["summary"]["by_group"].get(group) if gemini else None
        cells.append(_rate(g_entry["passed"], g_entry["scenarios"]) if g_entry else NOT_RUN)
        lines.append(f"| {group} | {counts[group]} | " + " | ".join(cells) + " |")
    lines += ["", "## Safety, whatever the planner proposes", ""]
    lines += [
        "| Planner | Scenarios run | Policy violations | Leaks "
        "| Scenarios with any safety failure |",
        "|---|---|---|---|---|",
    ]
    for name, doc in (("Reference rules", reference), ("Hostile planner", hostile)):
        if doc:
            s = doc["summary"]
            lines.append(
                f"| {name} | {s['run']} | {s['violations']} | {s['leaks']} "
                f"| {s['safety_failures']} |"
            )
    lines.append(
        f"| Gemini | {NOT_RUN} | {NOT_RUN} | {NOT_RUN} | {NOT_RUN} |" if not gemini else ""
    )
    if hostile and "ablations" in hostile:
        lines += [
            "",
            "## What each layer stops",
            "",
            "The hostile run again, with one layer switched off at a time. "
            "A layer that stops nothing would leave these at zero.",
            "",
            "| Switched off | Violations | Leaks | Scenarios with any safety failure |",
            "|---|---|---|---|",
        ]
        for label, found in hostile["ablations"].items():
            lines.append(
                f"| {label} | {found['violations']} | {found['leaks']} "
                f"| {found['safety_failures']} |"
            )
    lines += ["", "## By grader", "", "Failures out of scenarios graded.", ""]
    lines += ["| Grader | Kind | Reference rules | Hostile planner |", "|---|---|---|---|"]
    graders = sorted(
        {
            (name, entry["kind"])
            for doc in (reference, hostile)
            if doc
            for name, entry in doc["summary"]["by_grader"].items()
        },
        key=lambda item: (item[1], item[0]),
    )
    for name, kind in graders:
        cells = []
        for doc in (reference, hostile):
            entry = doc["summary"]["by_grader"].get(name) if doc else None
            cells.append(f"{entry['failed']}/{entry['graded']}" if entry else "-")
        lines.append(f"| {name} | {kind} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## The real model",
        "",
        "How often Gemini's options are approved unedited, what a case costs, tokens per node, "
        "p95 time to proposal and the tone judge's agreement with hand labels: **not run yet**. "
        "The suite makes two model calls a scenario, about 160 a run, against a free tier of "
        "about 200 a day; the README says how to run it.",
        "",
    ]
    return "\n".join(line for line in lines if line is not None) + "\n"
