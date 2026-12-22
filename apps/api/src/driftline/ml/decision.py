"""The expected-value rule that turns a probability into an action (protocol, section 7).

Act on an order when ``P(late) x late_cost x recovered_share > action_cost``. The
threshold is not tuned: it follows from three business assumptions kept in
``config/decision.toml``. This is why calibration matters: the rule takes the
probability at face value.
"""

import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

SENSITIVITY_FACTORS = (0.5, 2.0)
"""Each assumption is halved and doubled, one at a time."""

ASSUMPTIONS = ("late_cost", "recovered_share", "action_cost")


@dataclass(frozen=True)
class Assumptions:
    late_cost: float
    recovered_share: float
    action_cost: float
    currency: str = "BRL"

    def __post_init__(self) -> None:
        if self.late_cost <= 0 or self.action_cost <= 0:
            raise ValueError("late_cost and action_cost must be positive")
        if not 0 < self.recovered_share <= 1:
            raise ValueError("recovered_share must be in (0, 1]")

    @property
    def threshold(self) -> float:
        """The probability above which acting is worth its cost. Above 1, never act."""
        return self.action_cost / (self.late_cost * self.recovered_share)

    def act(self, p: np.ndarray) -> np.ndarray:
        acting: np.ndarray = np.asarray(p, dtype=float) > self.threshold
        return acting


def load(path: Path) -> Assumptions:
    """Read and validate the assumptions; unknown or missing keys are refused."""
    values = tomllib.loads(path.read_text(encoding="utf-8"))
    expected = {*ASSUMPTIONS, "currency"}
    if set(values) != expected:
        raise ValueError(
            f"{path.name} must hold exactly {sorted(expected)}, found {sorted(values)}"
        )
    return Assumptions(
        late_cost=float(values["late_cost"]),
        recovered_share=float(values["recovered_share"]),
        action_cost=float(values["action_cost"]),
        currency=str(values["currency"]),
    )


@dataclass(frozen=True)
class Value:
    """What the rule does on a set of scored orders."""

    threshold: float
    actions: int
    late_caught: int
    expected_saving: float
    """The model's own estimate: the sum over acted orders of p x L x e - c."""
    realised_saving: float
    """Against the outcomes: the sum over acted orders of late x L x e - c."""


def value(assumptions: Assumptions, p: np.ndarray, late: np.ndarray) -> Value:
    p = np.asarray(p, dtype=float)
    late = np.asarray(late, dtype=float)
    acting = assumptions.act(p)
    gain = assumptions.late_cost * assumptions.recovered_share
    return Value(
        threshold=assumptions.threshold,
        actions=int(acting.sum()),
        late_caught=int(late[acting].sum()),
        expected_saving=float((p[acting] * gain - assumptions.action_cost).sum()),
        realised_saving=float((late[acting] * gain - assumptions.action_cost).sum()),
    )


def sensitivity(assumptions: Assumptions) -> Iterator[tuple[str, float, Assumptions]]:
    """The base case, then each assumption halved and doubled with the others held."""
    yield "base", 1.0, assumptions
    for name in ASSUMPTIONS:
        for factor in SENSITIVITY_FACTORS:
            changed = getattr(assumptions, name) * factor
            if name == "recovered_share":
                changed = min(changed, 1.0)
            yield name, factor, replace(assumptions, **{name: changed})
