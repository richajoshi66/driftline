"""The protocol's metrics compute what the protocol says."""

import numpy as np
import pytest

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


def test_each_day_reviews_its_own_top_orders_up_to_the_budget() -> None:
    day = np.array([1, 1, 1, 2, 2])
    p = np.array([0.9, 0.1, 0.5, 0.2, 0.3])

    assert list(reviewed(day, p, budget=2)) == [True, False, True, True, True]


def test_a_constant_score_reviews_a_reproducible_arbitrary_subset() -> None:
    day = np.zeros(10, dtype=int)
    first = reviewed(day, np.full(10, 0.1), budget=3)

    assert first.sum() == 3
    assert list(first) == list(reviewed(day, np.full(10, 0.1), budget=3))


def _scored(late: list[int], p: list[float], day: list[int] | None = None) -> Scored:
    n = len(late)
    return Scored(
        np.array(late, dtype=bool),
        np.array(p, dtype=float),
        np.array(day if day is not None else [0] * n),
        np.arange(n, dtype=float) * 10,
    )


def test_recall_at_budget_is_the_share_of_late_orders_in_the_daily_review_lists() -> None:
    s = _scored([1, 0, 1, 0, 1], [0.9, 0.8, 0.1, 0.05, 0.7], [0, 0, 0, 1, 1])

    # Day 0 reviews orders 0 and 1 (budget 2); day 1 reviews both. Late: 0, 2, 4. Caught: 0, 4.
    assert summary(s, budget=2)["recall_at_budget"] == pytest.approx(2 / 3)
    # With the default budget of 50 a day, every order here is reviewed.
    assert recall_at_budget(s) == 1.0


def test_the_summary_reports_every_protocol_metric() -> None:
    s = _scored([1, 0, 0, 1], [0.8, 0.2, 0.3, 0.6])

    result = summary(s, budget=2)

    assert result["recall_at_budget"] == 1.0
    assert result["precision_at_budget"] == 1.0
    assert result["average_precision"] == 1.0
    assert result["brier"] == pytest.approx((0.04 + 0.04 + 0.09 + 0.16) / 4)
    assert result["lead_time_hours_median"] == pytest.approx(15.0)  # warning hours 0 and 30


def test_a_set_with_no_late_order_has_undefined_ranking_metrics() -> None:
    result = summary(_scored([0, 0], [0.1, 0.2]))

    assert np.isnan(result["recall_at_budget"])
    assert np.isnan(result["average_precision"])
    assert np.isnan(recall_at_budget(_scored([0, 0], [0.1, 0.2])))


def test_calibration_error_weighs_each_bins_gap_by_its_size() -> None:
    late = np.array([0, 0, 0, 1] * 25 + [1] * 100, dtype=float)
    p = np.array([0.25] * 100 + [0.99] * 100)

    assert expected_calibration_error(late, p, bins=2) == pytest.approx(0.005)
    curve = calibration_curve(late, p, bins=2)
    assert [(b["predicted"], b["observed"], b["orders"]) for b in curve] == [
        (0.25, 0.25, 100),
        (pytest.approx(0.99), 1.0, 100),
    ]


def test_bootstrap_intervals_contain_the_estimate_and_a_model_minus_itself_is_zero() -> None:
    rng = np.random.default_rng(1)
    days = np.repeat(np.arange(30), 20)
    late = rng.random(600) < 0.2
    p = np.where(late, rng.random(600) * 0.5 + 0.5, rng.random(600) * 0.7)
    s = Scored(late, p, days, np.ones(600))

    low, high = bootstrap({"m": s}, recall_at_budget, resamples=200)["m"]
    point, d_low, d_high = bootstrap_difference(s, s, recall_at_budget, resamples=50)

    assert low <= recall_at_budget(s) <= high
    assert (point, d_low, d_high) == (0.0, 0.0, 0.0)
