import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from driftline.ml.models import prior_shift

probabilities = st.floats(min_value=0.01, max_value=0.99)


def test_a_recent_rate_equal_to_the_reference_changes_nothing() -> None:
    p = np.array([0.02, 0.3, 0.9])

    assert prior_shift(p, np.full(3, 0.08), 0.08) == pytest.approx(p)


def test_a_higher_recent_rate_raises_every_probability() -> None:
    p = np.array([0.02, 0.3, 0.9])

    shifted = prior_shift(p, np.full(3, 0.2), 0.08)

    assert (shifted > p).all()
    # In odds: multiplied by odds(0.2) / odds(0.08).
    odds = shifted / (1 - shifted)
    assert odds == pytest.approx(p / (1 - p) * (0.25 / (0.08 / 0.92)))


def test_a_missing_recent_rate_leaves_the_probability_alone() -> None:
    p = np.array([0.3, 0.3])

    assert prior_shift(p, np.array([np.nan, 0.5]), 0.1)[0] == 0.3


def test_extreme_rates_stay_finite() -> None:
    shifted = prior_shift(np.array([0.5]), np.array([0.0]), 1.0)

    assert np.isfinite(shifted).all()
    assert 0 < shifted[0] < 0.5


@given(st.lists(probabilities, min_size=2, max_size=20), probabilities, probabilities)
def test_one_shift_for_every_order_keeps_their_order(
    p: list[float], recent: float, reference: float
) -> None:
    values = np.array(p)

    shifted = prior_shift(values, np.full(len(values), recent), reference)

    # Monotone: sorted by the original probability, the shifted ones never go down.
    assert (np.diff(shifted[np.argsort(values, kind="stable")]) >= 0).all()
