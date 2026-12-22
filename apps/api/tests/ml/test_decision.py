from pathlib import Path

import numpy as np
import pytest

from driftline.ml import paths
from driftline.ml.decision import Assumptions, load, sensitivity, value


def test_the_committed_assumptions_give_a_threshold_of_one_quarter() -> None:
    assumptions = load(paths.repo_root() / "config" / "decision.toml")

    assert assumptions == Assumptions(late_cost=40.0, recovered_share=0.3, action_cost=3.0)
    assert assumptions.threshold == pytest.approx(0.25)


def test_acts_only_strictly_above_the_threshold() -> None:
    assumptions = Assumptions(late_cost=40.0, recovered_share=0.25, action_cost=5.0)

    assert assumptions.act(np.array([0.4, 0.5, 0.6])).tolist() == [False, False, True]


def test_value_separates_the_models_estimate_from_what_happened() -> None:
    assumptions = Assumptions(late_cost=100.0, recovered_share=0.5, action_cost=10.0)
    p = np.array([0.9, 0.5, 0.1])
    late = np.array([1.0, 0.0, 1.0])

    result = value(assumptions, p, late)

    assert result.actions == 2
    assert result.late_caught == 1
    assert result.expected_saving == pytest.approx((0.9 * 50 - 10) + (0.5 * 50 - 10))
    assert result.realised_saving == pytest.approx((50 - 10) + (0 - 10))


def test_a_threshold_above_one_never_acts() -> None:
    assumptions = Assumptions(late_cost=10.0, recovered_share=0.1, action_cost=5.0)

    assert value(assumptions, np.array([0.99]), np.array([1.0])).actions == 0


def test_sensitivity_halves_and_doubles_one_assumption_at_a_time() -> None:
    base = Assumptions(late_cost=40.0, recovered_share=0.6, action_cost=3.0)

    cases = {(name, factor): a for name, factor, a in sensitivity(base)}

    assert len(cases) == 7
    assert cases["base", 1.0] == base
    assert cases["late_cost", 0.5].late_cost == 20.0
    assert cases["late_cost", 0.5].action_cost == 3.0
    assert cases["action_cost", 2.0].action_cost == 6.0
    assert cases["recovered_share", 2.0].recovered_share == 1.0  # a share is capped at 1


@pytest.mark.parametrize(
    ("late_cost", "recovered_share", "action_cost"),
    [(0.0, 0.3, 3.0), (40.0, 0.0, 3.0), (40.0, 1.5, 3.0), (40.0, 0.3, -1.0)],
)
def test_impossible_assumptions_are_refused(
    late_cost: float, recovered_share: float, action_cost: float
) -> None:
    with pytest.raises(ValueError, match="must be"):
        Assumptions(late_cost, recovered_share, action_cost)


def test_a_file_with_missing_or_extra_keys_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "decision.toml"
    path.write_text('currency = "BRL"\nlate_cost = 40.0\nsurprise = 1\n', encoding="utf-8")

    with pytest.raises(ValueError, match="must hold exactly"):
        load(path)
