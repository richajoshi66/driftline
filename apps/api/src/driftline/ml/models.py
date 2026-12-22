"""The candidates of the validation protocol (section 5), and their calibration.

Every candidate is a ``Candidate``: fit on a training frame, then give a raw
score for any frame. Learned candidates are calibrated afterwards on a separate,
more recent slice, with isotonic or sigmoid regression, by ``Calibrated``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from driftline.ml.features import categorical_names, feature_names
from driftline.ml.schema import Moment

CalibrationMethod = Literal["isotonic", "sigmoid", "none"]


class Candidate(Protocol):
    name: str
    params: Mapping[str, object]

    def fit(self, frame: pd.DataFrame, late: np.ndarray) -> "Candidate": ...

    def score(self, frame: pd.DataFrame) -> np.ndarray:
        """A number that ranks risk; a probability only after calibration."""
        ...


@dataclass
class AlwaysOnTime:
    """The training late rate for every order."""

    name: str = "always_on_time"
    params: Mapping[str, object] = field(default_factory=dict)
    rate: float = 0.0

    def fit(self, frame: pd.DataFrame, late: np.ndarray) -> "AlwaysOnTime":  # noqa: ARG002
        self.rate = float(np.mean(late))
        return self

    def score(self, frame: pd.DataFrame) -> np.ndarray:
        return np.full(len(frame), self.rate)


@dataclass
class LeadTime:
    """Less slack to the end of the promised day ranks as riskier. Nothing is learned."""

    name: str = "lead_time"
    params: Mapping[str, object] = field(default_factory=dict)

    def fit(self, frame: pd.DataFrame, late: np.ndarray) -> "LeadTime":  # noqa: ARG002
        return self

    def score(self, frame: pd.DataFrame) -> np.ndarray:
        return -frame["promise_days"].to_numpy(dtype=float)


def _split(moment: Moment) -> tuple[list[str], list[str]]:
    categorical = categorical_names(moment)
    numeric = [n for n in feature_names(moment) if n not in categorical]
    return numeric, categorical


@dataclass
class Logistic:
    moment: Moment
    c: float
    name: str = "logistic"
    params: Mapping[str, object] = field(default_factory=dict)
    pipeline: Pipeline | None = None

    def __post_init__(self) -> None:
        self.params = {"C": self.c}

    def fit(self, frame: pd.DataFrame, late: np.ndarray) -> "Logistic":
        numeric, categorical = _split(self.moment)
        prepare = ColumnTransformer(
            [
                (
                    "numeric",
                    Pipeline(
                        [
                            ("impute", SimpleImputer(strategy="median", add_indicator=True)),
                            ("scale", StandardScaler()),
                        ]
                    ),
                    numeric,
                ),
                (
                    "categorical",
                    OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=50),
                    categorical,
                ),
            ]
        )
        self.pipeline = Pipeline(
            [("prepare", prepare), ("model", LogisticRegression(alpha=1 / self.c, max_iter=2000))]
        )
        self.pipeline.fit(frame, late)
        return self

    def score(self, frame: pd.DataFrame) -> np.ndarray:
        if self.pipeline is None:
            raise RuntimeError("fit the model before scoring")
        return np.asarray(self.pipeline.predict_proba(frame)[:, 1])


@dataclass
class Gbm:
    moment: Moment
    learning_rate: float
    max_leaf_nodes: int
    min_samples_leaf: int
    name: str = "gbm"
    params: Mapping[str, object] = field(default_factory=dict)
    model: HistGradientBoostingClassifier | None = None
    categories: dict[str, list[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.params = {
            "learning_rate": self.learning_rate,
            "max_leaf_nodes": self.max_leaf_nodes,
            "min_samples_leaf": self.min_samples_leaf,
        }

    def encode(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Categories seen in training keep their codes; anything new is missing."""
        numeric, categorical = _split(self.moment)
        out = frame[numeric + categorical].copy()
        for name in categorical:
            known = frame[name].where(frame[name].isin(self.categories[name]))
            out[name] = pd.Categorical(known, categories=self.categories[name])
        return out

    def fit(self, frame: pd.DataFrame, late: np.ndarray) -> "Gbm":
        _, categorical = _split(self.moment)
        self.categories = {name: sorted(frame[name].astype(str).unique()) for name in categorical}
        self.model = HistGradientBoostingClassifier(
            learning_rate=self.learning_rate,
            max_leaf_nodes=self.max_leaf_nodes,
            min_samples_leaf=self.min_samples_leaf,
            max_iter=300,
            early_stopping=False,
            categorical_features="from_dtype",
            random_state=0,
        )
        self.model.fit(self.encode(frame), late)
        return self

    def score(self, frame: pd.DataFrame) -> np.ndarray:
        if self.model is None:
            raise RuntimeError("fit the model before scoring")
        return np.asarray(self.model.predict_proba(self.encode(frame))[:, 1])


@dataclass
class Calibrated:
    """A fitted candidate and a monotone map from its score to a probability."""

    base: Candidate
    method: CalibrationMethod
    isotonic: IsotonicRegression | None = None
    sigmoid: LogisticRegression | None = None

    def fit(self, frame: pd.DataFrame, late: np.ndarray) -> "Calibrated":
        raw = self.base.score(frame)
        if self.method == "isotonic":
            self.isotonic = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
            self.isotonic.fit(raw, late)
        elif self.method == "sigmoid":
            self.sigmoid = LogisticRegression(alpha=1e-6)
            self.sigmoid.fit(raw.reshape(-1, 1), late)
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        raw = self.base.score(frame)
        if self.isotonic is not None:
            return np.asarray(self.isotonic.predict(raw))
        if self.sigmoid is not None:
            return np.asarray(self.sigmoid.predict_proba(raw.reshape(-1, 1))[:, 1])
        return raw


def grid(moment: Moment) -> list[Candidate]:
    """Every learned configuration of the protocol, unfitted."""
    learned: list[Candidate] = [Logistic(moment, c) for c in (0.1, 1.0)]
    learned += [
        Gbm(moment, lr, leaves, leaf)
        for lr in (0.05, 0.1)
        for leaves in (15, 31)
        for leaf in (50, 200)
    ]
    return learned


RATE_CLIP = 0.005
"""Rates are clipped to [0.005, 0.995] before taking logits, so the shift stays finite."""


def _logit(x: np.ndarray) -> np.ndarray:
    clipped = np.clip(x, RATE_CLIP, 1 - RATE_CLIP)
    out: np.ndarray = np.log(clipped / (1 - clipped))
    return out


def prior_shift(p: np.ndarray, recent_rate: np.ndarray, reference_rate: float) -> np.ndarray:
    """Move calibrated probabilities from the calibration split's late rate to a recent one.

    ``logit(p') = logit(p) + logit(recent_rate) - logit(reference_rate)``, the secondary
    variant pre-registered in the protocol's addendum of 22 December 2026. ``recent_rate``
    is the ``global_late_rate_14d`` feature of each order (outcomes known in the 14 days
    before its moment); where it is missing the probability is left as it is. The shift
    is the same for every order scored at the same instant, so it barely changes the daily
    ranking: it changes the probabilities the expected-value rule reads.
    """
    p = np.asarray(p, dtype=float)
    recent_rate = np.asarray(recent_rate, dtype=float)
    shift = np.where(
        np.isnan(recent_rate), 0.0, _logit(recent_rate) - _logit(np.array(reference_rate))
    )
    shifted: np.ndarray = 1 / (1 + np.exp(-(_logit(p) + shift)))
    return np.where(np.isnan(recent_rate), p, shifted)
