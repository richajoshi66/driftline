"""A released risk model as plain numbers, and the scorer that reads it.

The chosen model is a logistic regression behind median imputation with
missing-value indicators, standardisation and one-hot encoding, followed by a
sigmoid (Platt) calibrator. All of that is linear up to the final squashing, so
the whole model is a short list of numbers. ``driftline.ml.release`` writes them
to JSON and refuses to if this scorer disagrees with scikit-learn.

Why JSON and not a pickle: loading a pickle runs code, and a pickle cannot be
reviewed in a diff. This file needs only numpy.

**Explanations are exact.** The model's log-odds is

    z = reference + sum of contributions

where ``reference`` is the log-odds of the average training order (every
standardised numeric at its mean, every category at its training frequencies),
a numeric feature contributes ``w * (x - mean) / scale`` plus its missing-value
indicator's term, and a categorical feature contributes its level's weight minus
the frequency-weighted mean of its weights. The calibrated probability is then
``sigmoid(slope * sigmoid(z) + intercept)``, which only rises with ``z``, so a
contribution that raises the log-odds always raises the probability.
"""

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from driftline.ml.features import MISSING

FORMAT = 1


@dataclass(frozen=True)
class Indicator:
    """The standardised 0/1 column that marks a missing value."""

    mean: float
    scale: float
    weight: float


@dataclass(frozen=True)
class Numeric:
    name: str
    median: float
    mean: float
    scale: float
    weight: float
    missing: Indicator | None

    def terms(self, values: np.ndarray) -> np.ndarray:
        absent = np.isnan(values)
        filled = np.where(absent, self.median, values)
        term = self.weight * (filled - self.mean) / self.scale
        if self.missing is not None:
            m = self.missing
            term = term + m.weight * (absent.astype(float) - m.mean) / m.scale
        out: np.ndarray = term
        return out


@dataclass(frozen=True)
class Categorical:
    name: str
    weights: Mapping[str, float]
    """Weight of each level seen often enough in training to have its own column."""
    infrequent: float | None
    """Weight shared by rare and unseen levels; ``None`` if training had none."""
    reference: float
    """The frequency-weighted mean weight over the training rows."""

    def terms(self, values: np.ndarray) -> np.ndarray:
        fallback = 0.0 if self.infrequent is None else self.infrequent
        weights = [self.weights.get(_level(v), fallback) for v in values]
        out: np.ndarray = np.asarray(weights, dtype=float) - self.reference
        return out


def _level(value: object) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return MISSING
    return str(value)


def _plain(value: object) -> object:
    """A JSON-ready copy of a feature value: numpy scalars unwrapped, NaN as None."""
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _sigmoid(z: np.ndarray) -> np.ndarray:
    out: np.ndarray = 1 / (1 + np.exp(-z))
    return out


@dataclass(frozen=True)
class Contribution:
    feature: str
    value: object
    contribution: float


@dataclass(frozen=True)
class Explanation:
    probability: float
    logit: float
    reference_logit: float
    contributions: list[Contribution]
    """Every feature, largest effect first. They sum to ``logit - reference_logit``."""


@dataclass(frozen=True)
class Artefact:
    version: str
    moment: str
    configuration: str
    month: str
    cutoff: str
    in_service_from: str
    trained_rows: int
    calibration_rows: int
    intercept: float
    numeric: tuple[Numeric, ...]
    categorical: tuple[Categorical, ...]
    calibration_slope: float
    calibration_intercept: float

    @property
    def reference_logit(self) -> float:
        return self.intercept + sum(c.reference for c in self.categorical)

    @property
    def feature_names(self) -> list[str]:
        return [n.name for n in self.numeric] + [c.name for c in self.categorical]

    def _terms(self, frame: pd.DataFrame) -> dict[str, np.ndarray]:
        terms = {n.name: n.terms(frame[n.name].to_numpy(dtype=float)) for n in self.numeric}
        for c in self.categorical:
            terms[c.name] = c.terms(frame[c.name].to_numpy(dtype=object))
        return terms

    def logits(self, frame: pd.DataFrame) -> np.ndarray:
        """The uncalibrated model's log-odds for every row of ``frame``."""
        total = np.full(len(frame), self.reference_logit)
        for term in self._terms(frame).values():
            total = total + term
        return total

    def calibrate(self, logits: np.ndarray) -> np.ndarray:
        raw = _sigmoid(logits)
        return _sigmoid(self.calibration_slope * raw + self.calibration_intercept)

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        """Calibrated probabilities of a late delivery."""
        return self.calibrate(self.logits(frame))

    def top_factors(self, frame: pd.DataFrame, k: int = 3) -> list[list[Contribution]]:
        """For every row, the ``k`` features that moved its log-odds most, largest first."""
        terms = self._terms(frame)
        names = list(terms)
        matrix = np.column_stack([terms[n] for n in names]) if names else np.zeros((len(frame), 0))
        order = np.argsort(-np.abs(matrix), axis=1, kind="stable")[:, :k]
        return [
            [
                Contribution(names[j], _plain(frame[names[j]].iloc[i]), float(matrix[i, j]))
                for j in order[i]
            ]
            for i in range(len(frame))
        ]

    def explain(self, features: Mapping[str, object]) -> Explanation:
        """One order's probability, and how much each feature moved it."""
        frame = pd.DataFrame([{name: features.get(name) for name in self.feature_names}])
        for n in self.numeric:
            frame[n.name] = pd.to_numeric(frame[n.name], errors="raise").astype(float)
        terms = {name: float(t[0]) for name, t in self._terms(frame).items()}
        logit = self.reference_logit + sum(terms.values())
        contributions = sorted(
            (Contribution(name, features.get(name), value) for name, value in terms.items()),
            key=lambda c: -abs(c.contribution),
        )
        return Explanation(
            probability=float(self.calibrate(np.array([logit]))[0]),
            logit=logit,
            reference_logit=self.reference_logit,
            contributions=contributions,
        )

    def to_json(self) -> dict[str, Any]:
        out = asdict(self)
        out["format"] = FORMAT
        out["categorical"] = [{**asdict(c), "weights": dict(c.weights)} for c in self.categorical]
        return out

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Artefact":
        if data.get("format") != FORMAT:
            raise ValueError(f"unsupported artefact format {data.get('format')!r}")
        numeric = tuple(
            Numeric(
                name=n["name"],
                median=float(n["median"]),
                mean=float(n["mean"]),
                scale=float(n["scale"]),
                weight=float(n["weight"]),
                missing=None if n["missing"] is None else Indicator(**n["missing"]),
            )
            for n in data["numeric"]
        )
        categorical = tuple(
            Categorical(
                name=c["name"],
                weights={str(k): float(v) for k, v in c["weights"].items()},
                infrequent=None if c["infrequent"] is None else float(c["infrequent"]),
                reference=float(c["reference"]),
            )
            for c in data["categorical"]
        )
        fields = {
            k: data[k] for k in cls.__dataclass_fields__ if k not in {"numeric", "categorical"}
        }
        return cls(**fields, numeric=numeric, categorical=categorical)
