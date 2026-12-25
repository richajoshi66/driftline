"""Drift: what a monitor sees in the surge of early 2018, and what retraining does about it.

**Development data only.** The final holdout (May to August 2018, with the
truckers' strike) was scored once and is never scored again, so this study runs
on the development folds' months, which hold the surge the protocol names.

The study, fixed in this file before it was run:

* **Frozen.** The chosen configuration for each moment (``selection.json``),
  trained once at 1 December 2017 (cut-off 24 November, after the embargo), then
  left alone while it scores every order from December 2017 to April 2018.
* **Retrained.** The same configuration retrained at each month's cut-off,
  as the deployed system does.
* **The monitor**, computed each week from what is known at the week's end:

  - **Score drift (PSI):** the week's frozen probabilities against the model's
    own calibration split, in ten quantile bins. Needs no labels.
  - **Calibration on matured labels:** orders of the last 28 days whose label
    is known by the week's end (a label is known at the end of the promised
    day), observed late rate against the frozen model's mean probability.

  It alarms when PSI exceeds ``PSI_ALARM`` or, with at least ``MIN_MATURED``
  matured labels, the observed rate is outside ``RATIO_BAND`` times the
  predicted one. Both thresholds are conventions, chosen before the run.

Reported: the weekly series, the first alarm, the week the true late rate first
left the band (known only in hindsight), and each month's Brier score and
calibration error for the frozen and the retrained model.

Usage (from ``apps/api``, with the data downloaded)::

    uv run python -m driftline.ml.drift run       # about ten minutes
    uv run python -m driftline.ml.drift render --check
"""

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

from driftline.ml import paths
from driftline.ml.data import load_raw
from driftline.ml.holdout import _DARK, _LIGHT, _SLOTS, build
from driftline.ml.metrics import expected_calibration_error
from driftline.ml.models import Calibrated, CalibrationMethod
from driftline.ml.schema import MOMENTS
from driftline.ml.train import Dataset, Fold, dataset, monthly_folds, split

REPORT = "drift.json"
DOCUMENT = "drift.md"
FIGURE = "drift.svg"
FROZEN = Fold(pd.Timestamp("2017-12-01"), pd.Timestamp("2018-05-01"))
MONTHS = tuple(pd.date_range("2017-12-01", "2018-04-01", freq="MS"))
PSI_ALARM = 0.2
RATIO_BAND = (2 / 3, 3 / 2)
MIN_MATURED = 200
MATURED_WINDOW = pd.Timedelta(days=28)
WEEK = pd.Timedelta(days=7)


def psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Population stability index of ``current`` against ``reference``'s quantile bins."""
    if len(reference) == 0 or len(current) == 0:
        raise ValueError("both samples need values")
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    expected = np.histogram(reference, edges)[0] / len(reference)
    actual = np.histogram(current, edges)[0] / len(current)
    expected = np.clip(expected, 1e-4, None)
    actual = np.clip(actual, 1e-4, None)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def alarm(psi_value: float, matured: int, ratio: float | None) -> list[str]:
    """Why the monitor alarms this week; empty when it does not."""
    reasons = []
    if psi_value > PSI_ALARM:
        reasons.append(f"score PSI {psi_value:.2f} > {PSI_ALARM}")
    if ratio is not None and matured >= MIN_MATURED and not RATIO_BAND[0] <= ratio <= RATIO_BAND[1]:
        reasons.append(
            f"observed/predicted {ratio:.2f} outside {RATIO_BAND[0]:.2f}-{RATIO_BAND[1]:.2f}"
        )
    return reasons


def _fit(
    data: Dataset, fold: Fold, entry: Mapping[str, Any]
) -> tuple[Calibrated, Dataset, Dataset]:
    fit, calibrate, evaluate = split(data, fold)
    model = Calibrated(build(entry, data.moment), cast(CalibrationMethod, entry["calibration"]))
    model.base.fit(fit.features, fit.late)
    model.fit(calibrate.features, calibrate.late)
    return model, calibrate, evaluate


def _brier(late: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean((p - late.astype(float)) ** 2))


def study(
    data: Dataset,
    entry: Mapping[str, Any],
    frozen_fold: Fold = FROZEN,
    months: tuple[pd.Timestamp, ...] = MONTHS,
) -> dict[str, Any]:
    frozen, calibrate, evaluate = _fit(data, frozen_fold, entry)
    reference = frozen.predict(calibrate.features)
    p_frozen = frozen.predict(evaluate.features)
    p_retrained = np.full(len(p_frozen), np.nan)
    times = evaluate.moment_time.to_numpy()
    for fold in monthly_folds(months):
        model, _, month = _fit(data, fold, entry)
        mask = (times >= np.datetime64(fold.start)) & (times < np.datetime64(fold.end))
        if mask.any():
            p_retrained[mask] = model.predict(month.features)
    late = evaluate.late
    known_at = evaluate.label_known_at.to_numpy()
    reference_rate = float(calibrate.late.mean())

    weeks: list[dict[str, Any]] = []
    start = frozen_fold.start + pd.Timedelta(days=(7 - frozen_fold.start.weekday()) % 7)
    while start + WEEK <= frozen_fold.end:
        end = start + WEEK
        in_week = (times >= np.datetime64(start)) & (times < np.datetime64(end))
        matured = (
            (times >= np.datetime64(end - MATURED_WINDOW))
            & (times < np.datetime64(end))
            & (known_at <= np.datetime64(end))
        )
        if in_week.sum() == 0:
            start = end
            continue
        drift = psi(reference, p_frozen[in_week])
        n_matured = int(matured.sum())
        ratio = None
        if n_matured:
            predicted = float(p_frozen[matured].mean())
            ratio = float(late[matured].mean()) / predicted if predicted > 0 else None
        weeks.append(
            {
                "week": str(start.date()),
                "orders": int(in_week.sum()),
                "late_rate": round(float(late[in_week].mean()), 4),
                "frozen_mean_p": round(float(p_frozen[in_week].mean()), 4),
                "retrained_mean_p": round(float(p_retrained[in_week].mean()), 4),
                "frozen_brier": round(_brier(late[in_week], p_frozen[in_week]), 4),
                "retrained_brier": round(_brier(late[in_week], p_retrained[in_week]), 4),
                "psi": round(drift, 4),
                "matured_labels": n_matured,
                "matured_ratio": None if ratio is None else round(ratio, 3),
                "alarm": alarm(drift, n_matured, ratio),
            }
        )
        start = end

    by_month = []
    for fold in monthly_folds(months):
        mask = (times >= np.datetime64(fold.start)) & (times < np.datetime64(fold.end))
        y = late[mask].astype(float)
        by_month.append(
            {
                "month": fold.name,
                "orders": int(mask.sum()),
                "late_rate": round(float(y.mean()), 4),
                "frozen_brier": round(_brier(late[mask], p_frozen[mask]), 4),
                "retrained_brier": round(_brier(late[mask], p_retrained[mask]), 4),
                "frozen_ece": round(expected_calibration_error(y, p_frozen[mask]), 4),
                "retrained_ece": round(expected_calibration_error(y, p_retrained[mask]), 4),
            }
        )
    first_alarm = next((w["week"] for w in weeks if w["alarm"]), None)
    truth = next(
        (
            w["week"]
            for w in weeks
            if not RATIO_BAND[0] <= w["late_rate"] / max(reference_rate, 1e-9) <= RATIO_BAND[1]
        ),
        None,
    )
    return {
        "configuration": entry["configuration"],
        "frozen_cutoff": str(frozen_fold.cutoff.date()),
        "reference_late_rate": round(reference_rate, 4),
        "first_alarm_week": first_alarm,
        "first_week_out_of_band_in_hindsight": truth,
        "weeks": weeks,
        "months": by_month,
    }


def run(raw_dir: Path, selection: Mapping[str, Any]) -> dict[str, Any]:
    raw = load_raw(raw_dir)
    report: dict[str, Any] = {
        "study": "driftline.ml.drift (development months only)",
        "psi_alarm": PSI_ALARM,
        "ratio_band": list(RATIO_BAND),
        "min_matured": MIN_MATURED,
        "matured_window_days": MATURED_WINDOW.days,
        "moments": {},
    }
    for moment in MOMENTS:
        report["moments"][moment] = study(
            dataset(raw, moment), selection["moments"][moment]["chosen"]
        )
        print(f"{moment}: done", flush=True)
    return report


# Rendering ------------------------------------------------------------------------------


def _f(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def render_document(report: Mapping[str, Any]) -> str:
    lines = [
        "# Drift in early 2018: what a monitor saw, and what retraining did",
        "",
        "Rendered from `drift.json` by `python -m driftline.ml.drift render`. "
        "The study is fixed in "
        "[`driftline/ml/drift.py`](../../apps/api/src/driftline/ml/drift.py).",
        "",
        "**Development months only** (December 2017 to April 2018). The holdout, with the "
        "truckers' strike, was scored once and is not scored again; these months were already "
        "used to choose the model, so this is a study of monitoring and retraining, not a new "
        "estimate of performance.",
        "",
        "A model trained once at 1 December 2017 (**frozen**) scores every order to the end of "
        "April, beside the same configuration retrained at each month's cut-off (**retrained**). "
        "Each week a monitor computes, from what is known at the week's end, the score PSI "
        f"against the frozen model's calibration split (alarm above {report['psi_alarm']}) and, "
        f"on orders of the last {report['matured_window_days']} days whose label is already known, "
        "the observed late rate over the predicted one (alarm outside "
        f"{report['ratio_band'][0]:.2f} to {report['ratio_band'][1]:.2f}, "
        f"with at least {report['min_matured']} labels).",
        "",
    ]
    for moment, m in report["moments"].items():
        weeks = m["weeks"]
        alarmed = sum(1 for w in weeks if w["alarm"])
        later = m["months"][1:]
        better_months = [r["month"] for r in later if r["retrained_brier"] < r["frozen_brier"]]
        better = ", ".join(better_months)
        better_count = len(better_months)
        worse = ", ".join(r["month"] for r in later if r["retrained_brier"] > r["frozen_brier"])
        lines += [
            f"## {moment}",
            "",
            f"Configuration `{m['configuration']}`, frozen at cut-off {m['frozen_cutoff']}; "
            f"late rate of its calibration split {m['reference_late_rate']:.1%}.",
            "",
            f"- The monitor alarmed in **{alarmed} of {len(weeks)} weeks**, the first in the "
            f"week of {m['first_alarm_week'] or 'none'}. The first week whose true late rate "
            "was outside the band, known only in hindsight: "
            f"{m['first_week_out_of_band_in_hindsight'] or 'none'}.",
            f"- Retraining each month lowered the Brier score in **{better_count} of "
            f"{len(m['months']) - 1} months** after the first ({better or 'none'}) and raised it "
            f"in {worse or 'none'}.",
            "",
            "| Month | Orders | Late rate | Brier, frozen | Brier, retrained "
            "| Calibration error, frozen | Calibration error, retrained |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for row in m["months"]:
            lines.append(
                f"| {row['month']} | {row['orders']:,} | {row['late_rate']:.1%} "
                f"| {_f(row['frozen_brier'], 4)} | {_f(row['retrained_brier'], 4)} "
                f"| {_f(row['frozen_ece'])} | {_f(row['retrained_ece'])} |"
            )
        lines += [
            "",
            "| Week | Orders | Late rate | Mean p, frozen | Mean p, retrained | PSI "
            "| Matured labels | Observed / predicted | Alarm |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for w in m["weeks"]:
            lines.append(
                f"| {w['week']} | {w['orders']:,} | {w['late_rate']:.1%} "
                f"| {w['frozen_mean_p']:.1%} | {w['retrained_mean_p']:.1%} | {w['psi']:.2f} "
                f"| {w['matured_labels']:,} | {_f(w['matured_ratio'], 2)} "
                f"| {'; '.join(w['alarm']) or '-'} |"
            )
        lines.append("")
    lines += [
        "![Weekly late rate against the frozen and retrained models' mean probability](drift.svg)",
        "",
        "## What this shows",
        "",
        "**The monitor, as fixed before the run, does not separate the surge from ordinary "
        "weeks.** The score PSI against the model's own calibration split is above 0.2 in "
        "almost every week, including the quiet weeks of January and late April: the inputs "
        "this model uses (recent late and handover rates, seller history) move a lot from week "
        "to week, so a threshold that is conventional for slowly changing populations fires "
        "all the time here. An alarm that is always on carries no information.",
        "",
        "**The labels arrive late.** A label is known only at the end of the promised day, "
        "about three weeks after a purchase, so the matured-label check sees the surge only "
        "after it has begun, and keeps alarming after it ends.",
        "",
        "**Retraining helps during the surge and hurts after the turns.** A model retrained "
        "at a month's cut-off learns the late rate of the weeks before it: it caught up during "
        "February and March and overshot in January (after the Black Friday backlog) and in "
        "April (after the surge), the same lag the protocol's addendum found for the "
        "prior-shift correction. Retraining monthly is not a cure for drift that turns "
        "faster than labels arrive.",
        "",
        "What would come next, and is not done here because it would be chosen after seeing "
        "these weeks: a PSI against the previous weeks rather than the training window, a "
        "sequential test on matured calibration, and features that react faster than labels "
        "(carrier scans, which Olist does not have).",
        "",
    ]
    return "\n".join(lines)


def render_figure(report: Mapping[str, Any]) -> str:
    moments = list(report["moments"])
    width, panel_h, left, top, gap = 760, 200, 64, 56, 70
    height = top + len(moments) * (panel_h + gap) + 30
    series = (
        ("late_rate", "Observed late rate", "best_gbm"),
        ("frozen_mean_p", "Frozen model, mean p", "chosen_prior_shift"),
        ("retrained_mean_p", "Retrained monthly, mean p", "chosen"),
    )
    peak = max(
        float(w[key])
        for m in report["moments"].values()
        for w in m["weeks"]
        for key, _, _ in series
    )
    limit = max(0.1, np.ceil(peak * 20) / 20)
    css = [
        f".surface{{fill:{_LIGHT['surface']}}} .text{{fill:{_LIGHT['text']}}} "
        f".muted{{fill:{_LIGHT['muted']}}} .grid{{stroke:{_LIGHT['grid']}}} "
        f".alarm{{fill:{_LIGHT['grid']}}}",
        *(f".s-{slot}{{stroke:{light};fill:{light}}}" for slot, (light, _) in _SLOTS.items()),
        "@media (prefers-color-scheme: dark){"
        f".surface{{fill:{_DARK['surface']}}} .text{{fill:{_DARK['text']}}} "
        f".muted{{fill:{_DARK['muted']}}} .grid{{stroke:{_DARK['grid']}}} "
        f".alarm{{fill:{_DARK['grid']}}} "
        + " ".join(f".s-{slot}{{stroke:{dark};fill:{dark}}}" for slot, (_, dark) in _SLOTS.items())
        + "}",
        "text{font-family:system-ui,-apple-system,'Segoe UI',sans-serif}",
    ]
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
        '<title id="title">Weekly late rate against frozen and retrained models</title>',
        '<desc id="desc">For each moment, the weekly observed late rate and the mean predicted '
        "probability of a model frozen at December 2017 and of one retrained monthly. Shaded "
        "weeks are those in which the monitor alarmed. The values are in drift.json.</desc>",
        f"<style>{' '.join(css)}</style>",
        f'<rect class="surface" width="{width}" height="{height}" rx="8"/>',
        f'<text class="text" x="{left}" y="28" font-size="15" font-weight="600">'
        "Late rate and mean predicted probability by week, December 2017 to April 2018</text>",
    ]
    plot_w = width - left - 180
    for row, moment in enumerate(moments):
        weeks = report["moments"][moment]["weeks"]
        base = top + row * (panel_h + gap) + 24
        n = max(len(weeks) - 1, 1)

        def x(i: int, n: int = n) -> float:
            return left + i / n * plot_w

        def y(v: float, base: float = base) -> float:
            return base + panel_h - v / limit * panel_h

        out.append(
            f'<text class="text" x="{left}" y="{base - 8}" font-size="13" font-weight="600">'
            f"{moment}</text>"
        )
        for i, w in enumerate(weeks):
            if w["alarm"]:
                out.append(
                    f'<rect class="alarm" x="{x(i) - plot_w / n / 2:.1f}" y="{base}" '
                    f'width="{plot_w / n:.1f}" height="{panel_h}"/>'
                )
        for t in np.arange(0, limit + 1e-9, 0.05):
            out.append(
                f'<line class="grid" x1="{left}" x2="{left + plot_w}" y1="{y(t):.1f}" '
                f'y2="{y(t):.1f}" stroke-width="1"/>'
            )
            out.append(
                f'<text class="muted" x="{left - 6}" y="{y(t) + 3:.1f}" font-size="10" '
                f'text-anchor="end">{t:.0%}</text>'
            )
        for i, w in enumerate(weeks):
            if i % 4 == 0:
                out.append(
                    f'<text class="muted" x="{x(i):.1f}" y="{base + panel_h + 16}" '
                    f'font-size="10" text-anchor="middle">{w["week"][5:]}</text>'
                )
        for key, label, slot in series:
            points = " ".join(f"{x(i):.1f},{y(float(w[key])):.1f}" for i, w in enumerate(weeks))
            out.append(
                f'<polyline class="s-{slot}" points="{points}" fill="none" stroke-width="2" '
                'stroke-linejoin="round" style="fill:none"/>'
            )
            last = weeks[-1]
            out.append(
                f'<text class="text" x="{left + plot_w + 8}" y="{y(float(last[key])) + 4:.1f}" '
                f'font-size="11">{label}</text>'
            )
    out.append(
        f'<text class="muted" x="{left}" y="{height - 10}" font-size="11">'
        "Shaded weeks: the monitor alarmed. Week starts are month-day.</text>"
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def rendered(report: Mapping[str, Any]) -> dict[str, str]:
    return {DOCUMENT: render_document(report), FIGURE: render_figure(report)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The drift study on development months")
    parser.add_argument("command", choices=["run", "render"])
    parser.add_argument("--data", type=Path, default=None)
    parser.add_argument("--reports", type=Path, default=None)
    parser.add_argument("--check", action="store_true", help="render: only check the files")
    args = parser.parse_args(argv)
    reports: Path = args.reports or paths.reports_dir()
    if args.command == "run":
        selection = json.loads((reports / "selection.json").read_text(encoding="utf-8"))
        report = run(args.data or paths.raw_dir(), selection)
        text = json.dumps(report, indent=1) + "\n"
        (reports / REPORT).write_text(text, encoding="utf-8", newline="\n")
    report = json.loads((reports / REPORT).read_text(encoding="utf-8"))
    stale = []
    for name, text in rendered(report).items():
        path = reports / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
    for name in stale:
        print(f"{name} does not match {REPORT}; run: python -m driftline.ml.drift render")
    if args.check and not stale:
        print(f"{DOCUMENT} and {FIGURE} match {REPORT}")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
