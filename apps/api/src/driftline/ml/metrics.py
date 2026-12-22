"""The metrics of the validation protocol (``ml/reports/protocol.md``, section 4).

All are pure functions of arrays: the label, the predicted probability, the
calendar day of the scoring moment and the hours of warning left.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss

BUDGET = 50
"""Orders a team can review per day."""
CALIBRATION_BINS = 15


@dataclass(frozen=True)
class Scored:
    """One evaluation set: labels, probabilities, day of each order, hours of warning."""

    late: np.ndarray
    p: np.ndarray
    day: np.ndarray
    warning_hours: np.ndarray

    def take(self, mask: np.ndarray) -> "Scored":
        return Scored(self.late[mask], self.p[mask], self.day[mask], self.warning_hours[mask])


def reviewed(day: np.ndarray, p: np.ndarray, budget: int = BUDGET) -> np.ndarray:
    """Which orders are in each day's top ``budget`` by probability.

    Ties are broken by a fixed pseudo-random order, so a constant score (the
    ``always_on_time`` baseline) reviews an arbitrary but reproducible 50 a day.
    """
    tiebreak = np.random.default_rng(0).random(len(p))
    order = np.lexsort((tiebreak, -p, day))
    sorted_days = day[order]
    starts = np.searchsorted(sorted_days, sorted_days, side="left")
    rank_in_day = np.arange(len(order)) - starts
    chosen = np.zeros(len(p), dtype=bool)
    chosen[order[rank_in_day < budget]] = True
    return chosen


def expected_calibration_error(
    late: np.ndarray, p: np.ndarray, bins: int = CALIBRATION_BINS
) -> float:
    """Mean |observed - predicted| over equal-count bins, weighted by bin size."""
    order = np.argsort(p, kind="stable")
    error = 0.0
    for chunk in np.array_split(order, bins):
        if len(chunk):
            error += len(chunk) * abs(late[chunk].mean() - p[chunk].mean())
    return float(error / len(p))


def calibration_curve(
    late: np.ndarray, p: np.ndarray, bins: int = CALIBRATION_BINS
) -> list[dict[str, float]]:
    order = np.argsort(p, kind="stable")
    return [
        {"predicted": float(p[c].mean()), "observed": float(late[c].mean()), "orders": len(c)}
        for c in np.array_split(order, bins)
        if len(c)
    ]


def summary(s: Scored, budget: int = BUDGET) -> dict[str, float]:
    """Every protocol metric for one evaluation set."""
    late = s.late.astype(bool)
    chosen = reviewed(s.day, s.p, budget)
    caught = chosen & late
    positives = int(late.sum())
    hours = s.warning_hours[caught]
    both_classes = 0 < positives < len(late)
    return {
        "orders": float(len(late)),
        "late": float(positives),
        "recall_at_budget": float(caught.sum() / positives) if positives else float("nan"),
        "precision_at_budget": float(caught.sum() / chosen.sum()) if chosen.any() else float("nan"),
        "average_precision": float(average_precision_score(late, s.p))
        if both_classes
        else float("nan"),
        "brier": float(brier_score_loss(late, s.p)),
        "log_loss": float(log_loss(late, np.clip(s.p, 1e-6, 1 - 1e-6), labels=[False, True])),
        "calibration_error": expected_calibration_error(late.astype(float), s.p),
        "lead_time_hours_median": float(np.median(hours)) if len(hours) else float("nan"),
        "lead_time_hours_p10": float(np.percentile(hours, 10)) if len(hours) else float("nan"),
    }


Statistic = Callable[[Scored], float]


def bootstrap(
    sets: Mapping[str, Scored], statistic: Statistic, resamples: int = 1000, seed: int = 0
) -> dict[str, tuple[float, float]]:
    """95% intervals from resampling days, with the same resampled days for every set.

    Using the same days for each model is what makes a difference between two
    models' intervals meaningful (see ``bootstrap_difference``).
    """
    first = next(iter(sets.values()))
    days = np.unique(first.day)
    rng = np.random.default_rng(seed)
    draws: dict[str, list[float]] = {name: [] for name in sets}
    index = {name: {d: np.flatnonzero(s.day == d) for d in days} for name, s in sets.items()}
    for _ in range(resamples):
        sample = rng.choice(days, size=len(days), replace=True)
        for name, s in sets.items():
            rows = np.concatenate([index[name][d] for d in sample])
            # Resampled copies of one day must stay separate days for the daily budget.
            copy = np.repeat(np.arange(len(sample)), [len(index[name][d]) for d in sample])
            draws[name].append(
                statistic(Scored(s.late[rows], s.p[rows], copy, s.warning_hours[rows]))
            )
    return {
        name: (float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5)))
        for name, v in draws.items()
    }


def bootstrap_difference(
    a: Scored, b: Scored, statistic: Statistic, resamples: int = 1000, seed: int = 0
) -> tuple[float, float, float]:
    """Point estimate and 95% interval of ``statistic(a) - statistic(b)`` over the same days."""
    days = np.unique(a.day)
    rng = np.random.default_rng(seed)
    ia = {d: np.flatnonzero(a.day == d) for d in days}
    ib = {d: np.flatnonzero(b.day == d) for d in days}
    diffs = []
    for _ in range(resamples):
        sample = rng.choice(days, size=len(days), replace=True)
        values = []
        for s, idx in ((a, ia), (b, ib)):
            rows = np.concatenate([idx[d] for d in sample])
            copy = np.repeat(np.arange(len(sample)), [len(idx[d]) for d in sample])
            values.append(statistic(Scored(s.late[rows], s.p[rows], copy, s.warning_hours[rows])))
        diffs.append(values[0] - values[1])
    point = statistic(a) - statistic(b)
    return float(point), float(np.nanpercentile(diffs, 2.5)), float(np.nanpercentile(diffs, 97.5))


def recall_at_budget(s: Scored) -> float:
    """The primary metric alone, cheap enough to bootstrap."""
    late = s.late.astype(bool)
    positives = int(late.sum())
    if not positives:
        return float("nan")
    return float((reviewed(s.day, s.p) & late).sum() / positives)
