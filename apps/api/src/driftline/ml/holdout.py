"""Score the final holdout once, as the protocol and its addendum of 22 December 2026 say.

From ``apps/api``, after ``train select`` has committed ``ml/reports/selection.json``::

    uv run python -m driftline.ml.holdout score            # once; refuses to run again
    uv run python -m driftline.ml.holdout render           # rewrite holdout.md and the figure
    uv run python -m driftline.ml.holdout render --check   # fail if they are out of date

Walk-forward: each holdout month is scored by models trained at that month's cut-off,
with the same purge, embargo and calibration split as the development folds. Every
order is scored by its month's models and the months are pooled. Five series are
reported for each moment:

``chosen``
    The configuration the protocol's rule chose on the development folds. The primary result.
``chosen_prior_shift``
    The same probabilities moved to the recent known late rate (``models.prior_shift``).
``best_gbm``
    The best gradient-boosting configuration on the development folds (addendum, B).
``lead_time``, ``always_on_time``
    The baselines.
"""

import argparse
import json
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

from driftline.ml import paths
from driftline.ml.audit import sync
from driftline.ml.data import load_raw
from driftline.ml.decision import Assumptions, load, sensitivity, value
from driftline.ml.metrics import (
    Scored,
    bootstrap,
    bootstrap_difference,
    calibration_curve,
    expected_calibration_error,
    recall_at_budget,
    reviewed,
    summary,
)
from driftline.ml.models import (
    AlwaysOnTime,
    Calibrated,
    CalibrationMethod,
    Candidate,
    Gbm,
    LeadTime,
    Logistic,
    prior_shift,
)
from driftline.ml.schema import MOMENTS, Moment
from driftline.ml.train import (
    HOLDOUT_MONTHS,
    Dataset,
    choose,
    dataset,
    monthly_folds,
    scored,
    split,
)

REPORT = "holdout.json"
DOCUMENT = "holdout.md"
FIGURE = "holdout-calibration.svg"
MODEL_CARD = "model-card.md"
SELECTION = "selection.json"

MONTHS = HOLDOUT_MONTHS
RESAMPLES = 1000

SERIES = ("chosen", "chosen_prior_shift", "best_gbm", "lead_time", "always_on_time")
LEARNED = ("chosen", "chosen_prior_shift", "best_gbm")
TOP_CATEGORIES = 10

REGIONS = {
    **dict.fromkeys(("AC", "AP", "AM", "PA", "RO", "RR", "TO"), "North"),
    **dict.fromkeys(("AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"), "North-east"),
    **dict.fromkeys(("DF", "GO", "MT", "MS"), "Centre-west"),
    **dict.fromkeys(("ES", "MG", "RJ", "SP"), "South-east"),
    **dict.fromkeys(("PR", "RS", "SC"), "South"),
}
"""Brazil's five official regions, by the customer's state."""


class RefusedError(RuntimeError):
    """The holdout would be scored a second time, or before the selection exists."""


# Fitting --------------------------------------------------------------------------------


def build(entry: Mapping[str, Any], moment: Moment) -> Candidate:
    """An unfitted candidate from a configuration recorded in ``selection.json``."""
    params = entry["params"]
    if entry["candidate"] == "logistic":
        return Logistic(moment, float(params["C"]))
    if entry["candidate"] == "gbm":
        return Gbm(
            moment,
            float(params["learning_rate"]),
            int(params["max_leaf_nodes"]),
            int(params["min_samples_leaf"]),
        )
    raise ValueError(f"unknown candidate {entry['candidate']!r}")


def _concat(parts: list[Dataset]) -> Dataset:
    return Dataset(
        parts[0].moment,
        pd.concat([p.features for p in parts]),
        np.concatenate([p.late for p in parts]),
        pd.concat([p.label_known_at for p in parts]),
        pd.concat([p.moment_time for p in parts]),
        pd.concat([p.outcome for p in parts]),
    )


def walk_forward(
    data: Dataset, selection: Mapping[str, Any], months: tuple[pd.Timestamp, ...]
) -> tuple[Dataset, dict[str, np.ndarray], list[dict[str, Any]], dict[str, str]]:
    """Every holdout order, each series' probabilities for it, and what each month trained on."""
    moment = data.moment
    chosen = selection["chosen"]
    gbm = choose(selection["folds"], family="gbm")
    names = {
        "chosen": chosen["configuration"],
        "chosen_prior_shift": f"{chosen['configuration']} + prior shift",
        "best_gbm": gbm["configuration"],
        "lead_time": "lead_time/isotonic",
        "always_on_time": "always_on_time/none",
    }
    parts: list[Dataset] = []
    predictions: dict[str, list[np.ndarray]] = {name: [] for name in SERIES}
    months_trained: list[dict[str, Any]] = []
    for fold in monthly_folds(months):
        fit, calibrate, evaluate = split(data, fold)
        if len(evaluate.late) == 0:
            continue
        models: dict[str, tuple[Candidate, str]] = {
            "chosen": (build(chosen, moment), chosen["calibration"]),
            "best_gbm": (build(gbm, moment), gbm["calibration"]),
            "lead_time": (LeadTime(), "isotonic"),
            "always_on_time": (AlwaysOnTime(), "none"),
        }
        for name, (candidate, method) in models.items():
            candidate.fit(fit.features, fit.late)
            model = Calibrated(candidate, cast(CalibrationMethod, method))
            model.fit(calibrate.features, calibrate.late)
            predictions[name].append(model.predict(evaluate.features))
        recent = evaluate.features["global_late_rate_14d"].to_numpy(dtype=float)
        predictions["chosen_prior_shift"].append(
            prior_shift(predictions["chosen"][-1], recent, float(calibrate.late.mean()))
        )
        parts.append(evaluate)
        months_trained.append(
            {
                "month": fold.name,
                "cutoff": str(fold.cutoff.date()),
                "fit_rows": len(fit.late),
                "calibration_rows": len(calibrate.late),
                "calibration_late_rate": float(calibrate.late.mean()),
                "orders": len(evaluate.late),
            }
        )
    if not parts:
        raise ValueError("no holdout orders in the given months")
    pooled = {name: np.concatenate(p) for name, p in predictions.items()}
    return _concat(parts), pooled, months_trained, names


# Measuring ------------------------------------------------------------------------------


def _brier(s: Scored) -> float:
    return float(np.mean((s.p - s.late) ** 2))


def _precision(s: Scored) -> float:
    chosen = reviewed(s.day, s.p)
    return float((chosen & s.late.astype(bool)).sum() / chosen.sum()) if chosen.any() else math.nan


def _calibration(s: Scored) -> float:
    return expected_calibration_error(s.late.astype(float), s.p)


INTERVALS: dict[str, Callable[[Scored], float]] = {
    "recall_at_budget": recall_at_budget,
    "precision_at_budget": _precision,
    "brier": _brier,
    "calibration_error": _calibration,
}


def slice_rows(s: Scored, labels: pd.Series) -> list[dict[str, Any]]:
    """One row per slice value. The review list is the pooled daily top 50, not the slice's."""
    on_list = reviewed(s.day, s.p)
    late = s.late.astype(bool)
    values = labels.to_numpy()
    rows = []
    for label in pd.unique(values):
        mask = values == label
        n_late = int(late[mask].sum())
        rows.append(
            {
                "slice": str(label),
                "orders": int(mask.sum()),
                "late": n_late,
                "late_rate": float(late[mask].mean()),
                "mean_p": float(s.p[mask].mean()),
                "brier": float(np.mean((s.p[mask] - s.late[mask]) ** 2)),
                "recall_at_budget": float((on_list & late & mask).sum() / n_late)
                if n_late
                else math.nan,
            }
        )
    return rows


def slices(data: Dataset, sets: Mapping[str, Scored]) -> dict[str, Any]:
    features = data.features
    categories = features["category"].value_counts().head(TOP_CATEGORIES).index
    by: dict[str, pd.Series] = {
        "region": features["customer_state"].map(REGIONS).fillna("Unknown"),
        "shipping": pd.Series(
            np.where(features["same_state"].to_numpy() == 1, "same state", "cross state")
        ),
        "category": features["category"].where(features["category"].isin(categories)),
    }
    out: dict[str, Any] = {
        "month": {
            name: slice_rows(s, data.moment_time.dt.strftime("%Y-%m").reset_index(drop=True))
            for name, s in sets.items()
        }
    }
    for key, labels in by.items():
        labels = labels.reset_index(drop=True)
        rows = slice_rows(sets["chosen"], labels.fillna("(other)"))
        lead = {
            r["slice"]: r["recall_at_budget"]
            for r in slice_rows(sets["lead_time"], labels.fillna("(other)"))
        }
        for row in rows:
            row["lead_time_recall_at_budget"] = lead[row["slice"]]
        out[key] = sorted(
            (r for r in rows if r["slice"] != "(other)"), key=lambda r: -int(r["orders"])
        )
    return out


def decisions(
    assumptions: Assumptions, sets: Mapping[str, Scored]
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for name in LEARNED:
        s = sets[name]
        days = len(np.unique(s.day))
        rows = []
        for assumption, factor, case in sensitivity(assumptions):
            result = value(case, s.p, s.late)
            rows.append(
                {
                    "assumption": assumption,
                    "factor": factor,
                    "threshold": result.threshold,
                    "actions": result.actions,
                    "actions_per_day": result.actions / days,
                    "late_caught": result.late_caught,
                    "expected_saving": result.expected_saving,
                    "realised_saving": result.realised_saving,
                }
            )
        out[name] = rows
    return out


def measure(
    data: Dataset,
    predictions: Mapping[str, np.ndarray],
    assumptions: Assumptions,
    resamples: int,
) -> dict[str, Any]:
    sets = {name: scored(data, predictions[name]) for name in SERIES}
    headline = {name: summary(s) for name, s in sets.items()}
    for metric, statistic in INTERVALS.items():
        for name, interval in bootstrap(sets, statistic, resamples=resamples).items():
            headline[name][f"{metric}_low"], headline[name][f"{metric}_high"] = interval
    point, low, high = bootstrap_difference(
        sets["chosen"], sets["lead_time"], recall_at_budget, resamples=resamples
    )
    delivered = (data.outcome != "not_delivered").to_numpy()
    return {
        "headline": headline,
        "failure_test": {
            "statistic": "recall_at_budget(chosen) - recall_at_budget(lead_time)",
            "difference": point,
            "low": low,
            "high": high,
            "failed": bool(low <= 0),
        },
        "without_never_delivered": {name: summary(s.take(delivered)) for name, s in sets.items()},
        "slices": slices(data, sets),
        "decisions": decisions(assumptions, sets),
        "calibration_curves": {
            name: calibration_curve(sets[name].late.astype(float), sets[name].p) for name in LEARNED
        },
    }


def score(
    raw_dir: Path,
    selection: Mapping[str, Any],
    assumptions: Assumptions,
    moments: tuple[Moment, ...] = MOMENTS,
) -> dict[str, Any]:
    raw = load_raw(raw_dir)
    report: dict[str, Any] = {
        "protocol": "ml/reports/protocol.md",
        "assumptions": {
            "currency": assumptions.currency,
            "late_cost": assumptions.late_cost,
            "recovered_share": assumptions.recovered_share,
            "action_cost": assumptions.action_cost,
            "threshold": assumptions.threshold,
        },
        "moments": {},
    }
    for moment in moments:
        data, predictions, months_trained, names = walk_forward(
            dataset(raw, moment), selection["moments"][moment], MONTHS
        )
        print(f"{moment}: scored {len(data.late)} holdout orders", flush=True)
        report["moments"][moment] = {
            "configurations": names,
            "months": months_trained,
            **measure(data, predictions, assumptions, RESAMPLES),
        }
    return report


# Reporting ------------------------------------------------------------------------------


def clean(value: Any) -> Any:
    """NaN and infinity become null, so the report is valid JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [clean(v) for v in value]
    return value


def _f(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _ci(row: Mapping[str, Any], metric: str, digits: int = 3) -> str:
    return (
        f"{_f(row[metric], digits)} ({_f(row[f'{metric}_low'], digits)} to "
        f"{_f(row[f'{metric}_high'], digits)})"
    )


def _money(value: float, currency: str) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}{currency} {abs(value):,.0f}"


def render_document(report: Mapping[str, Any]) -> str:
    a = report["assumptions"]
    currency = "R$" if a["currency"] == "BRL" else a["currency"]
    lines = [
        "# The final holdout",
        "",
        "Generated by `python -m driftline.ml.holdout` from `holdout.json`; do not edit by hand.",
        "Scored once, as the [validation protocol](protocol.md) and its addendum of 22 December",
        "2026 say. The model chosen on the development folds is the primary result; everything",
        "else is reported beside it. Intervals are 95%, from resampling days.",
    ]
    for moment, m in report["moments"].items():
        names = m["configurations"]
        h = m["headline"]
        test = m["failure_test"]
        lines += [
            "",
            f"## `{moment}`",
            "",
            "Each month is scored by models trained at its own cut-off:",
            "",
            "| Month | Cut-off | Trained on | Calibrated on | Calibration late rate | Orders |",
            "|---|---|---:|---:|---:|---:|",
            *(
                f"| {r['month']} | {r['cutoff']} | {r['fit_rows']:,} | {r['calibration_rows']:,} "
                f"| {_f(r['calibration_late_rate'])} | {r['orders']:,} |"
                for r in m["months"]
            ),
            "",
            "| Series | Configuration | Recall at 50 a day | Precision at 50 a day "
            "| Average precision | Brier | Calibration error | Median warning (h) |",
            "|---|---|---|---|---:|---|---|---:|",
            *(
                f"| {name} | `{names[name]}` | {_ci(h[name], 'recall_at_budget')} "
                f"| {_ci(h[name], 'precision_at_budget')} | {_f(h[name]['average_precision'])} "
                f"| {_ci(h[name], 'brier', 4)} | {_ci(h[name], 'calibration_error')} "
                f"| {_f(h[name]['lead_time_hours_median'], 0)} |"
                for name in SERIES
            ),
            "",
            f"Holdout orders: {int(h['chosen']['orders']):,}, of which "
            f"{int(h['chosen']['late']):,} late.",
            "",
            f"**Failure test (protocol, section 8).** Recall of `chosen` minus `lead_time`: "
            f"{_f(test['difference'])} ({_f(test['low'])} to {_f(test['high'])}). "
            + (
                "The interval includes zero or lies below it: **the chosen model fails.**"
                if test["failed"]
                else "The interval lies above zero: the chosen model passes."
            ),
            "",
            "### By month",
            "",
            "Mean predicted probability against the observed late rate, and Brier score:",
            "",
            "| Month | Orders | Late rate | "
            + " | ".join(f"{n}: mean p | {n}: Brier" for n in LEARNED)
            + " | chosen: recall |",
            "|---|---:|---:|" + "---:|---:|" * len(LEARNED) + "---:|",
        ]
        months = m["slices"]["month"]
        for i, row in enumerate(months["chosen"]):
            cells = []
            for n in LEARNED:
                r = months[n][i]
                cells += [_f(r["mean_p"]), _f(r["brier"], 4)]
            lines.append(
                f"| {row['slice']} | {row['orders']:,} | {_f(row['late_rate'])} | "
                + " | ".join(cells)
                + f" | {_f(row['recall_at_budget'])} |"
            )
        for key, title in (
            ("region", "By destination region"),
            ("shipping", "Same-state and cross-state shipping"),
            ("category", f"The {TOP_CATEGORIES} largest product categories"),
        ):
            lines += [
                "",
                f"### {title}",
                "",
                "Recall is the share of the slice's late orders on the pooled daily review list.",
                "",
                "| Slice | Orders | Late rate | chosen: mean p | chosen: Brier | chosen: recall "
                "| lead_time: recall |",
                "|---|---:|---:|---:|---:|---:|---:|",
                *(
                    f"| {r['slice']} | {r['orders']:,} | {_f(r['late_rate'])} | {_f(r['mean_p'])} "
                    f"| {_f(r['brier'], 4)} | {_f(r['recall_at_budget'])} "
                    f"| {_f(r['lead_time_recall_at_budget'])} |"
                    for r in m["slices"][key]
                ),
            ]
        w = m["without_never_delivered"]
        lines += [
            "",
            "### Sensitivity: never-delivered orders removed",
            "",
            "| Series | Orders | Late | Recall at 50 a day | Brier | Calibration error |",
            "|---|---:|---:|---:|---:|---:|",
            *(
                f"| {n} | {int(w[n]['orders']):,} | {int(w[n]['late']):,} "
                f"| {_f(w[n]['recall_at_budget'])} | {_f(w[n]['brier'], 4)} "
                f"| {_f(w[n]['calibration_error'])} |"
                for n in SERIES
            ),
            "",
            "### The expected-value rule",
            "",
            f"Act when P(late) x {currency} {a['late_cost']:g} x {a['recovered_share']:g} > "
            f"{currency} {a['action_cost']:g}, that is above {a['threshold']:.3f} "
            "([assumptions](../../config/decision.toml)). Expected saving is what the model's "
            "probabilities promise; realised saving is what the outcomes deliver.",
            "",
            "| Series | Case | Threshold | Actions | Per day | Late among them "
            "| Expected saving | Realised saving |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        for n in LEARNED:
            for r in m["decisions"][n]:
                case = (
                    "base" if r["assumption"] == "base" else f"{r['assumption']} x {r['factor']:g}"
                )
                if n != "chosen" and case != "base":
                    continue
                lines.append(
                    f"| {n} | {case} | {_f(r['threshold'])} | {r['actions']:,} "
                    f"| {_f(r['actions_per_day'], 1)} | {r['late_caught']:,} "
                    f"| {_money(r['expected_saving'], currency)} "
                    f"| {_money(r['realised_saving'], currency)} |"
                )
        lines += ["", "Sensitivity rows are shown for `chosen`; all are in `holdout.json`."]
    lines += [
        "",
        "## Calibration",
        "",
        f"![Reliability diagrams for both moments]({FIGURE})",
        "",
        "Fifteen equal-count bins. A point on the diagonal means the predicted probability "
        "matched the observed late rate. The bins are in `holdout.json`.",
    ]
    return "\n".join(lines) + "\n"


# The figure: small multiples, one panel per moment and series, on their own surface.

_LIGHT = {"surface": "#ffffff", "text": "#191919", "muted": "#666666", "grid": "#e6e6e6"}
_DARK = {"surface": "#191919", "text": "#efefef", "muted": "#9c9c9c", "grid": "#383838"}
_SLOTS = {  # the first three categorical slots, validated all-pairs in both modes
    "chosen": ("#257de0", "#338ced"),
    "chosen_prior_shift": ("#f47230", "#e76624"),
    "best_gbm": ("#00b894", "#00a888"),
}
_TITLES = {
    "chosen": "Chosen (logistic)",
    "chosen_prior_shift": "Chosen + prior shift",
    "best_gbm": "Best gradient boosting",
}


def render_figure(report: Mapping[str, Any]) -> str:
    moments = list(report["moments"])
    panel, gap, left, top, bottom = 200, 36, 64, 56, 48
    width = left + len(LEARNED) * panel + (len(LEARNED) - 1) * gap + 24
    height = top + len(moments) * (panel + bottom + 28)
    curves = [
        bin_
        for m in report["moments"].values()
        for n in LEARNED
        for bin_ in m["calibration_curves"][n]
    ]
    peak = float(max([b["predicted"] for b in curves] + [b["observed"] for b in curves] + [0.1]))
    limit = math.ceil(peak * 10) / 10
    ticks = [round(0.1 * i, 1) for i in range(round(limit * 10) + 1)]

    def x(v: float, col: int) -> float:
        return left + col * (panel + gap) + v / limit * panel

    def y(v: float, row: int) -> float:
        return top + row * (panel + bottom + 28) + 28 + panel - v / limit * panel

    css = [
        f".surface{{fill:{_LIGHT['surface']}}} .text{{fill:{_LIGHT['text']}}} "
        f".muted{{fill:{_LIGHT['muted']}}} .grid{{stroke:{_LIGHT['grid']}}} "
        f".diagonal{{stroke:{_LIGHT['muted']}}} .ring{{stroke:{_LIGHT['surface']}}}",
        *(f".s-{n}{{stroke:{light};fill:{light}}}" for n, (light, _) in _SLOTS.items()),
        "@media (prefers-color-scheme: dark){"
        f".surface{{fill:{_DARK['surface']}}} .text{{fill:{_DARK['text']}}} "
        f".muted{{fill:{_DARK['muted']}}} .grid{{stroke:{_DARK['grid']}}} "
        f".diagonal{{stroke:{_DARK['muted']}}} .ring{{stroke:{_DARK['surface']}}} "
        + " ".join(f".s-{n}{{stroke:{dark};fill:{dark}}}" for n, (_, dark) in _SLOTS.items())
        + "}",
        "text{font-family:system-ui,-apple-system,'Segoe UI',sans-serif}",
    ]
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        'aria-labelledby="title desc">',
        '<title id="title">Reliability diagrams on the holdout</title>',
        '<desc id="desc">Predicted probability of a late delivery against the observed late '
        "rate, in fifteen equal-count bins, for each moment and series. The bins are listed "
        "in holdout.json.</desc>",
        f"<style>{' '.join(css)}</style>",
        f'<rect class="surface" width="{width}" height="{height}" rx="8"/>',
        f'<text class="text" x="{left}" y="28" font-size="15" font-weight="600">'
        "Predicted against observed late rate, holdout</text>",
    ]
    for row, moment in enumerate(moments):
        out.append(
            f'<text class="text" x="{left}" y="{y(limit, row) - 22:.1f}" font-size="13" '
            f'font-weight="600">{moment}</text>'
        )
        for col, name in enumerate(LEARNED):
            out.append(
                f'<text class="muted" x="{x(0, col):.1f}" y="{y(limit, row) - 6:.1f}" '
                f'font-size="12">{_TITLES[name]}</text>'
            )
            for t in ticks:
                out.append(
                    f'<line class="grid" x1="{x(0, col):.1f}" x2="{x(limit, col):.1f}" '
                    f'y1="{y(t, row):.1f}" y2="{y(t, row):.1f}" stroke-width="1"/>'
                )
                out.append(
                    f'<text class="muted" x="{x(t, col):.1f}" y="{y(0, row) + 16:.1f}" '
                    f'font-size="10" text-anchor="middle">{t:g}</text>'
                )
                if col == 0:
                    out.append(
                        f'<text class="muted" x="{x(0, col) - 6:.1f}" y="{y(t, row) + 3:.1f}" '
                        f'font-size="10" text-anchor="end">{t:g}</text>'
                    )
            out.append(
                f'<line class="diagonal" x1="{x(0, col):.1f}" y1="{y(0, row):.1f}" '
                f'x2="{x(limit, col):.1f}" y2="{y(limit, row):.1f}" stroke-width="1" '
                'stroke-dasharray="4 4"/>'
            )
            bins = report["moments"][moment]["calibration_curves"][name]
            points = " ".join(
                f"{x(b['predicted'], col):.1f},{y(b['observed'], row):.1f}" for b in bins
            )
            out.append(
                f'<polyline class="s-{name}" points="{points}" fill="none" stroke-width="2" '
                'stroke-linejoin="round" style="fill:none"/>'
            )
            out += [
                f'<circle class="s-{name} ring" cx="{x(b["predicted"], col):.1f}" '
                f'cy="{y(b["observed"], row):.1f}" r="4" stroke-width="2" '
                f'style="paint-order:stroke"/>'
                for b in bins
            ]
        out.append(
            f'<text class="muted" x="{x(0, 0) - 44:.1f}" y="{y(limit / 2, row):.1f}" '
            f'font-size="11" text-anchor="middle" transform="rotate(-90 {x(0, 0) - 44:.1f} '
            f'{y(limit / 2, row):.1f})">Observed late rate</text>'
        )
        out.append(
            f'<text class="muted" x="{(x(0, 0) + x(limit, len(LEARNED) - 1)) / 2:.1f}" '
            f'y="{y(0, row) + 34:.1f}" font-size="11" text-anchor="middle">'
            "Predicted probability (bin mean)</text>"
        )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def card_blocks(report: Mapping[str, Any]) -> dict[str, str]:
    """The model card's numbers, rendered from the holdout report."""
    a = report["assumptions"]
    currency = "R$" if a["currency"] == "BRL" else a["currency"]
    moments = report["moments"]
    headline = [
        "| Moment | Holdout orders (late) | Recall at 50 a day: chosen | lead_time "
        "| Difference (95% interval) | Section 8 | Brier: chosen | constant "
        "| Calibration error: chosen |",
        "|---|---:|---:|---:|---|---|---:|---:|---:|",
    ]
    decision = [
        "| Moment | Series | Actions | Late among them | Share late "
        "| Expected saving | Realised saving |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    shipping = [
        "| Moment | Shipping | Orders | Late rate | Recall: chosen | Recall: lead_time |",
        "|---|---|---:|---:|---:|---:|",
    ]
    shift = [
        "| Moment | Month | Late rate | Mean p: chosen | Mean p: shifted "
        "| Brier: chosen | Brier: shifted |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for moment, m in moments.items():
        h, t = m["headline"], m["failure_test"]
        headline.append(
            f"| `{moment}` | {int(h['chosen']['orders']):,} ({int(h['chosen']['late']):,}) "
            f"| {_f(h['chosen']['recall_at_budget'])} | {_f(h['lead_time']['recall_at_budget'])} "
            f"| {_f(t['difference'])} ({_f(t['low'])} to {_f(t['high'])}) "
            f"| {'**fails**' if t['failed'] else 'passes'} | {_f(h['chosen']['brier'], 4)} "
            f"| {_f(h['always_on_time']['brier'], 4)} | {_f(h['chosen']['calibration_error'])} |"
        )
        for name in LEARNED:
            base = m["decisions"][name][0]
            share = base["late_caught"] / base["actions"] if base["actions"] else None
            decision.append(
                f"| `{moment}` | {name} | {base['actions']:,} | {base['late_caught']:,} "
                f"| {_f(share)} | {_money(base['expected_saving'], currency)} "
                f"| {_money(base['realised_saving'], currency)} |"
            )
        for row in m["slices"]["shipping"]:
            shipping.append(
                f"| `{moment}` | {row['slice']} | {row['orders']:,} | {_f(row['late_rate'])} "
                f"| {_f(row['recall_at_budget'])} | {_f(row['lead_time_recall_at_budget'])} |"
            )
        months = m["slices"]["month"]
        for plain, moved in zip(months["chosen"], months["chosen_prior_shift"], strict=True):
            shift.append(
                f"| `{moment}` | {plain['slice']} | {_f(plain['late_rate'])} "
                f"| {_f(plain['mean_p'])} | {_f(moved['mean_p'])} "
                f"| {_f(plain['brier'], 4)} | {_f(moved['brier'], 4)} |"
            )
    return {
        "headline": "\n".join(headline),
        "decision": "\n".join(decision),
        "shipping": "\n".join(shipping),
        "shift": "\n".join(shift),
    }


def rendered(report: Mapping[str, Any], reports: Path) -> dict[str, str]:
    """Every file generated from the holdout report; the model card only if it exists."""
    files = {DOCUMENT: render_document(report), FIGURE: render_figure(report)}
    card = reports / MODEL_CARD
    if card.exists():
        files[MODEL_CARD] = sync(card.read_text(encoding="utf-8"), card_blocks(report))
    return files


def write(report: Mapping[str, Any], reports: Path) -> None:
    """Rendered from the cleaned report, exactly as ``render`` will read it back."""
    report = clean(report)
    (reports / REPORT).write_text(
        json.dumps(report, indent=1, allow_nan=False) + "\n", encoding="utf-8", newline="\n"
    )
    for name, text in rendered(report, reports).items():
        (reports / name).write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the final holdout, once")
    parser.add_argument("command", choices=["score", "render"])
    parser.add_argument("--data", type=Path, default=None)
    parser.add_argument("--reports", type=Path, default=None)
    parser.add_argument("--decision", type=Path, default=None)
    parser.add_argument("--check", action="store_true", help="render: only check the files")
    args = parser.parse_args(argv)
    reports: Path = args.reports or paths.reports_dir()

    if args.command == "render":
        report = json.loads((reports / REPORT).read_text(encoding="utf-8"))
        expected = rendered(report, reports)
        if args.check:
            stale = [
                name
                for name, text in expected.items()
                if not (reports / name).exists()
                or (reports / name).read_text(encoding="utf-8") != text
            ]
            for name in stale:
                print(f"{name} does not match {REPORT}; run: python -m driftline.ml.holdout render")
            if not stale:
                print(f"{', '.join(expected)} match {REPORT}")
            return 1 if stale else 0
        write(report, reports)
        return 0

    try:
        if (reports / REPORT).exists():
            raise RefusedError(f"{REPORT} exists: the holdout is scored once. Nothing was run.")
        if not (reports / SELECTION).exists():
            raise RefusedError(f"no {SELECTION}: run `train select` and commit it first.")
    except RefusedError as refused:
        print(refused)
        return 2
    selection = json.loads((reports / SELECTION).read_text(encoding="utf-8"))
    assumptions = load(args.decision or paths.repo_root() / "config" / "decision.toml")
    report = score(args.data or paths.raw_dir(), selection, assumptions)
    write(report, reports)
    for moment, m in report["moments"].items():
        test = m["failure_test"]
        print(
            f"{moment}: recall {m['headline']['chosen']['recall_at_budget']:.3f}, "
            f"minus lead_time {test['difference']:.3f} ({test['low']:.3f} to {test['high']:.3f})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
