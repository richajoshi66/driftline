"""Train and select on the development folds, exactly as ``ml/reports/protocol.md`` says.

From ``apps/api``, after ``scripts/download_olist.py``::

    uv run python -m driftline.ml.train select     # development folds only, about an hour
    uv run python -m driftline.ml.train render     # rewrite selection.md from selection.json

The holdout is never touched here. ``select`` writes every configuration's
result on every development fold, and the configuration the protocol's rule
chooses, to ``ml/reports/selection.json``, and a readable summary of it to
``selection.md``. Every number in the summary is generated from the JSON.
"""

import argparse
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from driftline.ml import paths
from driftline.ml.data import RawTables, load_raw
from driftline.ml.features import build_features
from driftline.ml.labels import labels, population
from driftline.ml.metrics import Scored, summary
from driftline.ml.models import (
    AlwaysOnTime,
    Calibrated,
    CalibrationMethod,
    Candidate,
    LeadTime,
    grid,
)
from driftline.ml.schema import MOMENTS, Moment

EMBARGO = pd.Timedelta(days=7)
CALIBRATION_SHARE = 0.15
DEVELOPMENT_MONTHS = tuple(pd.date_range("2017-09-01", "2018-04-01", freq="MS"))
HOLDOUT_MONTHS = tuple(pd.date_range("2018-05-01", "2018-08-01", freq="MS"))
TIE_MARGIN = 0.005
"""Configurations within half a percentage point of the best recall are compared on Brier score."""


@dataclass(frozen=True)
class Dataset:
    """Every scored order of one moment: features, label, and the instants that matter."""

    moment: Moment
    features: pd.DataFrame
    late: np.ndarray
    label_known_at: pd.Series
    moment_time: pd.Series
    outcome: pd.Series

    def take(self, mask: np.ndarray) -> "Dataset":
        return Dataset(
            self.moment,
            self.features[mask],
            self.late[mask],
            self.label_known_at[mask],
            self.moment_time[mask],
            self.outcome[mask],
        )


def dataset(raw: RawTables, moment: Moment) -> Dataset:
    label_table = labels(raw.orders)
    ids = population(raw.orders, moment).order_ids
    features = build_features(raw, label_table, moment, ids)
    rows = label_table.loc[ids]
    return Dataset(
        moment=moment,
        features=features,
        late=rows["late"].to_numpy(dtype=bool),
        label_known_at=rows["label_known_at"],
        moment_time=features["moment_time"],
        outcome=rows["outcome"],
    )


@dataclass(frozen=True)
class Fold:
    start: pd.Timestamp
    end: pd.Timestamp

    @property
    def cutoff(self) -> pd.Timestamp:
        return self.start - EMBARGO

    @property
    def name(self) -> str:
        return f"{self.start:%Y-%m}"


def monthly_folds(months: tuple[pd.Timestamp, ...]) -> list[Fold]:
    return [Fold(m, m + pd.offsets.MonthBegin(1)) for m in months]


def split(data: Dataset, fold: Fold) -> tuple[Dataset, Dataset, Dataset]:
    """(fit, calibrate, evaluate). Training rows are purged: labels known by the cut-off."""
    known = (data.label_known_at <= fold.cutoff).to_numpy()
    training = data.take(known)
    order = np.argsort(training.moment_time.to_numpy(), kind="stable")
    boundary = int(len(order) * (1 - CALIBRATION_SHARE))
    fit_mask = np.zeros(len(order), dtype=bool)
    fit_mask[order[:boundary]] = True
    times = data.moment_time
    evaluate = ((times >= fold.start) & (times < fold.end)).to_numpy()
    return training.take(fit_mask), training.take(~fit_mask), data.take(evaluate)


def scored(data: Dataset, p: np.ndarray) -> Scored:
    times = data.moment_time
    end_of_promise = data.label_known_at
    return Scored(
        late=data.late,
        p=p,
        day=times.dt.normalize().to_numpy().astype("datetime64[D]").astype(np.int64),
        warning_hours=((end_of_promise - times).dt.total_seconds() / 3600).to_numpy(),
    )


def configuration_name(candidate: Candidate, method: CalibrationMethod) -> str:
    params = ",".join(f"{k}={v}" for k, v in candidate.params.items())
    return f"{candidate.name}({params})/{method}" if params else f"{candidate.name}/{method}"


def evaluate_fold(
    data: Dataset, fold: Fold, candidates: list[Candidate]
) -> Iterator[dict[str, Any]]:
    """Fit every candidate once, calibrate it each way, and score the fold."""
    fit, calibrate, evaluate = split(data, fold)
    baselines: list[tuple[Candidate, tuple[CalibrationMethod, ...]]] = [
        (AlwaysOnTime(), ("none",)),
        (LeadTime(), ("isotonic",)),  # a ranking rule; isotonic only maps it to a probability
    ]
    both: tuple[CalibrationMethod, ...] = ("isotonic", "sigmoid")
    learned = [(c, both) for c in candidates]
    for candidate, methods in baselines + learned:
        started = time.perf_counter()
        candidate.fit(fit.features, fit.late)
        fitted_seconds = time.perf_counter() - started
        for method in methods:
            model = Calibrated(candidate, method).fit(calibrate.features, calibrate.late)
            metrics = summary(scored(evaluate, model.predict(evaluate.features)))
            yield {
                "configuration": configuration_name(candidate, method),
                "candidate": candidate.name,
                "params": dict(candidate.params),
                "calibration": method,
                "fold": fold.name,
                "cutoff": str(fold.cutoff.date()),
                "fit_rows": len(fit.late),
                "calibration_rows": len(calibrate.late),
                "fit_seconds": round(fitted_seconds, 2),
                **metrics,
            }


def choose(results: list[dict[str, Any]], family: str | None = None) -> dict[str, Any]:
    """The protocol's rule: best mean recall; within half a point of it, lowest mean Brier.

    ``family`` restricts the rule to one candidate, as the addendum of 22 December 2026
    does to pick the best gradient-boosting configuration for the holdout comparison.
    """
    frame = pd.DataFrame(results)
    learned = frame[~frame["candidate"].isin(["always_on_time", "lead_time"])]
    if family is not None:
        learned = learned[learned["candidate"] == family]
    means = learned.groupby("configuration")[["recall_at_budget", "brier"]].mean()
    best = means["recall_at_budget"].max()
    contenders = means[means["recall_at_budget"] >= best - TIE_MARGIN]
    chosen = str(contenders["brier"].idxmin())
    row = learned[learned["configuration"] == chosen].iloc[0]
    return {
        "configuration": chosen,
        "candidate": str(row["candidate"]),
        "params": row["params"],
        "calibration": str(row["calibration"]),
        "mean_recall_at_budget": float(means["recall_at_budget"][chosen]),
        "mean_brier": float(means["brier"][chosen]),
        "best_mean_recall_at_budget": float(best),
        "contenders": sorted(contenders.index.tolist()),
    }


def select(
    raw: RawTables,
    moments: tuple[Moment, ...] = MOMENTS,
    months: tuple[pd.Timestamp, ...] = DEVELOPMENT_MONTHS,
) -> dict[str, Any]:
    report: dict[str, Any] = {"protocol": "ml/reports/protocol.md", "moments": {}}
    for moment in moments:
        data = dataset(raw, moment)
        results: list[dict[str, Any]] = []
        for fold in monthly_folds(months):
            results.extend(evaluate_fold(data, fold, grid(moment)))
            print(f"{moment} {fold.name}: {len(results)} results", flush=True)
        means = (
            pd.DataFrame(results)
            .groupby("configuration")[
                [
                    "recall_at_budget",
                    "precision_at_budget",
                    "average_precision",
                    "brier",
                    "calibration_error",
                ]
            ]
            .mean()
            .sort_values("recall_at_budget", ascending=False)
        )
        report["moments"][moment] = {
            "chosen": choose(results),
            "mean_by_configuration": {
                name: {k: float(v) for k, v in row.items()} for name, row in means.iterrows()
            },
            "folds": results,
        }
    return report


BASELINES = ("always_on_time/none", "lead_time/isotonic")


def _row(name: str, means: dict[str, float]) -> str:
    return (
        f"| `{name}` | {means['recall_at_budget']:.3f} | {means['precision_at_budget']:.3f} "
        f"| {means['average_precision']:.3f} | {means['brier']:.4f} "
        f"| {means['calibration_error']:.3f} |"
    )


def render_selection(report: dict[str, Any]) -> str:
    """The selection report as Markdown, every number taken from ``report``."""
    lines = [
        "# Model selection on the development folds",
        "",
        "Generated by `python -m driftline.ml.train` from `selection.json`; do not edit by hand.",
        "The rule is the [validation protocol](protocol.md), section 6. The holdout is not",
        "used here. Means are over the development folds; each fold is one month.",
    ]
    header = [
        "| Configuration | Recall at 50 a day | Precision at 50 a day "
        "| Average precision | Brier | Calibration error |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for moment, entry in report["moments"].items():
        chosen = entry["chosen"]
        means: dict[str, dict[str, float]] = entry["mean_by_configuration"]
        learned = [name for name in means if name not in BASELINES]
        best_gbm = next((name for name in learned if name.startswith("gbm")), None)
        shown = [chosen["configuration"]]
        shown += [name for name in learned if name != chosen["configuration"]][:3]
        if best_gbm is not None and best_gbm not in shown:
            shown.append(best_gbm)
        shown += [name for name in BASELINES if name in means]
        lines += [
            "",
            f"## `{moment}`",
            "",
            f"Chosen: **`{chosen['configuration']}`**, mean recall "
            f"{chosen['mean_recall_at_budget']:.3f}. Configurations within half a point of the "
            f"best: {', '.join(f'`{c}`' for c in chosen['contenders'])}.",
            "",
            *header,
            *(_row(name, means[name]) for name in shown),
            "",
            f"The four best configurations by recall, the best gradient-boosting one, and the "
            f"baselines; all {len(means)} are in `selection.json`.",
            "",
            "Recall at 50 a day for the chosen configuration and the baselines, by fold:",
            "",
            "| Fold | Orders | Late | "
            + " | ".join(f"`{n}`" for n in shown[:1] + list(BASELINES))
            + " |",
            "|---|---:|---:|" + "---:|" * (1 + len(BASELINES)),
        ]
        by_fold: dict[str, dict[str, Any]] = {}
        for result in entry["folds"]:
            by_fold.setdefault(result["fold"], {})[result["configuration"]] = result
        for fold, results in by_fold.items():
            first = next(iter(results.values()))
            cells = [
                f"{results[n]['recall_at_budget']:.3f}" if n in results else "n/a"
                for n in [chosen["configuration"], *BASELINES]
            ]
            lines.append(
                f"| {fold} | {int(first['orders']):,} | {int(first['late']):,} | "
                + " | ".join(cells)
                + " |"
            )
    return "\n".join(lines) + "\n"


def write(report: dict[str, Any], reports: Path) -> None:
    (reports / "selection.json").write_text(
        json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    (reports / "selection.md").write_text(render_selection(report), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train and select on the development folds")
    parser.add_argument("command", choices=["select", "render"])
    parser.add_argument("--data", type=Path, default=None)
    parser.add_argument("--reports", type=Path, default=None)
    args = parser.parse_args(argv)
    reports = args.reports or paths.reports_dir()
    if args.command == "render":
        report = json.loads((reports / "selection.json").read_text(encoding="utf-8"))
    else:
        report = select(load_raw(args.data or paths.raw_dir()))
    write(report, reports)
    for moment, entry in report["moments"].items():
        chosen = entry["chosen"]
        print(
            f"{moment}: {chosen['configuration']} mean recall {chosen['mean_recall_at_budget']:.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
