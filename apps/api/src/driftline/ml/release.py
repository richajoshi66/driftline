"""Release the chosen model, one artefact per moment and month, with a manifest.

From ``apps/api``, after the holdout has been scored::

    uv run python -m driftline.ml.release          # train, export, verify, write ml/models/
    uv run python -m driftline.ml.release --check  # the files match the manifest (no data needed)

Each month's model is trained exactly as the walk-forward evaluation trained it:
the same purge, embargo, calibration split and configuration. So the model in
service at an instant is the one the protocol evaluated for that instant, and a
replay of June 2018 never sees a model that was trained on July.

An export is written only if its scores equal scikit-learn's, to 1e-9, on every
row it was fitted, calibrated and evaluated on.
"""

import argparse
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from driftline.ml import paths
from driftline.ml.artefact import FORMAT, Artefact, Categorical, Indicator, Numeric
from driftline.ml.data import load_raw
from driftline.ml.features import categorical_names, feature_names
from driftline.ml.holdout import build
from driftline.ml.models import Calibrated, Logistic
from driftline.ml.schema import MOMENTS, Moment
from driftline.ml.train import (
    DEVELOPMENT_MONTHS,
    HOLDOUT_MONTHS,
    Dataset,
    Fold,
    dataset,
    monthly_folds,
    split,
)

MANIFEST = "manifest.json"
TOLERANCE = 1e-9
MONTHS = DEVELOPMENT_MONTHS + HOLDOUT_MONTHS
LICENCE = (
    "Trained on the Brazilian E-Commerce Public Dataset by Olist, under CC BY-NC-SA 4.0 "
    "(https://creativecommons.org/licenses/by-nc-sa/4.0/). Shared under the same licence."
)


class ExportMismatchError(RuntimeError):
    """The exported numbers do not reproduce scikit-learn's scores."""


def export(
    model: Calibrated, fit_frame: pd.DataFrame, moment: Moment, fold: Fold, rows: tuple[int, int]
) -> Artefact:
    """The fitted ``Logistic`` + sigmoid calibration, as an ``Artefact``."""
    base = model.base
    if not isinstance(base, Logistic) or base.pipeline is None or model.sigmoid is None:
        raise TypeError("only a fitted logistic model with sigmoid calibration can be exported")
    prepare = base.pipeline.named_steps["prepare"]
    regression = base.pipeline.named_steps["model"]
    coef = np.asarray(regression.coef_[0], dtype=float)
    categorical = categorical_names(moment)
    numeric = [n for n in feature_names(moment) if n not in categorical]

    pipe = prepare.named_transformers_["numeric"]
    imputer, scaler = pipe.named_steps["impute"], pipe.named_steps["scale"]
    out_names = list(pipe.get_feature_names_out(numeric))
    at = {name: i for i, name in enumerate(out_names)}
    numeric_terms = []
    for name in numeric:
        if name not in at:  # entirely missing in training: scikit-learn dropped it
            continue
        i = at[name]
        flag = at.get(f"missingindicator_{name}")
        numeric_terms.append(
            Numeric(
                name=name,
                median=float(imputer.statistics_[numeric.index(name)]),
                mean=float(scaler.mean_[i]),
                scale=float(scaler.scale_[i]),
                weight=float(coef[i]),
                missing=None
                if flag is None
                else Indicator(
                    mean=float(scaler.mean_[flag]),
                    scale=float(scaler.scale_[flag]),
                    weight=float(coef[flag]),
                ),
            )
        )

    encoder = prepare.named_transformers_["categorical"]
    offset = len(out_names)
    categorical_terms = []
    for index, name in enumerate(categorical):
        rare = encoder.infrequent_categories_[index]
        rare_set = set() if rare is None else {str(v) for v in rare}
        frequent = [str(v) for v in encoder.categories_[index] if str(v) not in rare_set]
        weights = {level: float(coef[offset + j]) for j, level in enumerate(frequent)}
        offset += len(frequent)
        infrequent = None
        if rare is not None:
            infrequent = float(coef[offset])
            offset += 1
        unweighted = Categorical(name, weights, infrequent, reference=0.0)
        reference = float(unweighted.terms(fit_frame[name].to_numpy(dtype=object)).mean())
        categorical_terms.append(Categorical(name, weights, infrequent, reference))
    if offset != len(coef):
        raise ExportMismatchError(f"mapped {offset} of {len(coef)} coefficients")

    return Artefact(
        version=f"{moment}@{fold.name}",
        moment=moment,
        configuration=f"logistic(C={base.c})/sigmoid",
        month=fold.name,
        cutoff=str(fold.cutoff.date()),
        in_service_from=str(fold.start.date()),
        trained_rows=rows[0],
        calibration_rows=rows[1],
        intercept=float(regression.intercept_[0]),
        numeric=tuple(numeric_terms),
        categorical=tuple(categorical_terms),
        calibration_slope=float(model.sigmoid.coef_[0][0]),
        calibration_intercept=float(model.sigmoid.intercept_[0]),
    )


def verify(artefact: Artefact, model: Calibrated, *frames: pd.DataFrame) -> float:
    """The largest difference from scikit-learn over ``frames``; refuses above tolerance."""
    worst = 0.0
    for frame in frames:
        if len(frame):
            worst = max(
                worst, float(np.max(np.abs(artefact.predict(frame) - model.predict(frame))))
            )
    if worst > TOLERANCE:
        raise ExportMismatchError(f"{artefact.version}: differs from scikit-learn by {worst:.2e}")
    return worst


def release_moment(
    data: Dataset, chosen: Mapping[str, Any], months: tuple[pd.Timestamp, ...]
) -> list[tuple[Artefact, float]]:
    if chosen["candidate"] != "logistic" or chosen["calibration"] != "sigmoid":
        raise TypeError(f"cannot export {chosen['configuration']}: only logistic/sigmoid")
    released = []
    for fold in monthly_folds(months):
        fit, calibrate, evaluate = split(data, fold)
        candidate = build(chosen, data.moment)
        candidate.fit(fit.features, fit.late)
        model = Calibrated(candidate, "sigmoid").fit(calibrate.features, calibrate.late)
        artefact = export(
            model, fit.features, data.moment, fold, (len(fit.late), len(calibrate.late))
        )
        worst = verify(artefact, model, fit.features, calibrate.features, evaluate.features)
        released.append((artefact, worst))
        print(f"{artefact.version}: verified, largest difference {worst:.1e}", flush=True)
    return released


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _metrics(holdout: Mapping[str, Any], moment: str) -> dict[str, Any]:
    m = holdout["moments"][moment]
    chosen, lead, test = m["headline"]["chosen"], m["headline"]["lead_time"], m["failure_test"]
    return {
        "source": "ml/reports/holdout.json",
        "recall_at_budget": chosen["recall_at_budget"],
        "recall_at_budget_low": chosen["recall_at_budget_low"],
        "recall_at_budget_high": chosen["recall_at_budget_high"],
        "lead_time_recall_at_budget": lead["recall_at_budget"],
        "difference": test["difference"],
        "difference_low": test["low"],
        "difference_high": test["high"],
        "passes_protocol_test": not test["failed"],
        "brier": chosen["brier"],
        "calibration_error": chosen["calibration_error"],
    }


def write(
    released: Mapping[str, list[tuple[Artefact, float]]],
    holdout: Mapping[str, Any],
    out: Path,
) -> None:
    entries = []
    for moment, artefacts in released.items():
        (out / moment).mkdir(parents=True, exist_ok=True)
        for artefact, worst in artefacts:
            file = out / moment / f"{artefact.month}.json"
            file.write_text(
                json.dumps(artefact.to_json(), indent=1) + "\n", encoding="utf-8", newline="\n"
            )
            entries.append(
                {
                    "version": artefact.version,
                    "moment": moment,
                    "month": artefact.month,
                    "in_service_from": artefact.in_service_from,
                    "file": f"{moment}/{artefact.month}.json",
                    "sha256": _sha256(file),
                    "largest_difference_from_sklearn": worst,
                }
            )
    manifest = {
        "format": FORMAT,
        "licence": LICENCE,
        "model_card": "ml/reports/model-card.md",
        "protocol": "ml/reports/protocol.md",
        "metrics": {moment: _metrics(holdout, moment) for moment in released},
        "models": entries,
    }
    (out / MANIFEST).write_text(
        json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n"
    )


def check(out: Path) -> list[str]:
    """Problems with the released files: a changed, missing or unlisted artefact."""
    manifest = json.loads((out / MANIFEST).read_text(encoding="utf-8"))
    listed = {entry["file"]: entry["sha256"] for entry in manifest["models"]}
    problems = []
    for file, sha in listed.items():
        path = out / file
        if not path.exists():
            problems.append(f"{file} is in the manifest but missing")
        elif _sha256(path) != sha:
            problems.append(f"{file} does not match its SHA-256 in the manifest")
    on_disk = {p.relative_to(out).as_posix() for p in out.glob("*/*.json")}
    problems += [f"{file} is not in the manifest" for file in sorted(on_disk - set(listed))]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release the chosen model")
    parser.add_argument("--data", type=Path, default=None)
    parser.add_argument("--reports", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--check", action="store_true", help="only check files against manifest")
    args = parser.parse_args(argv)
    out: Path = args.out or paths.models_dir()
    if args.check:
        problems = check(out)
        for problem in problems:
            print(problem)
        if not problems:
            print(f"every artefact in {out.name}/ matches {MANIFEST}")
        return 1 if problems else 0

    reports: Path = args.reports or paths.reports_dir()
    selection = json.loads((reports / "selection.json").read_text(encoding="utf-8"))
    holdout = json.loads((reports / "holdout.json").read_text(encoding="utf-8"))
    raw = load_raw(args.data or paths.raw_dir())
    released: dict[str, list[tuple[Artefact, float]]] = {
        moment: release_moment(dataset(raw, moment), selection["moments"][moment]["chosen"], MONTHS)
        for moment in MOMENTS
    }
    write(released, holdout, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
