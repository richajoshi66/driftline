# 3. Serve the model as reviewed numbers, one per month, with exact explanations

Date: 2026-12-23. Status: accepted.

## Context

The design assumed calibrated gradient boosting, SHAP explanations and artefacts in object storage. The validation protocol chose logistic regression with sigmoid calibration at both moments ([selection.md](../../ml/reports/selection.md)), and the holdout has been scored with it. Three things follow from that choice and from how the console will be used:

- The console will replay 2017–2018. Whatever model scores a replayed order must not have been trained on outcomes from after that order's moment.
- The model has to be stored somewhere the API can load it, and the stored model has to be the one that was evaluated.
- The shipment view needs a plain explanation of each score.

## Options considered for the artefact

1. **A pickled scikit-learn pipeline (joblib).** One line to write and load. But loading a pickle executes code, and it ties the service to the exact scikit-learn version that wrote it. A pickle also can't be reviewed in a pull request.
2. **ONNX.** Portable and safe to load, but it adds a converter and a runtime for what is a dot product.
3. **The model's numbers in JSON**: per numeric feature the imputation median, standardisation mean and scale, weight and missing-indicator terms; per categorical feature each level's weight; the intercept and the calibrator's slope and intercept. The scorer is a short module that needs only numpy. The release refuses an export whose scores differ from scikit-learn's by more than 1e-9 on any training, calibration or evaluation row. On the real data the largest difference over all 24 artefacts is 3e-15.

## Options considered for which model is served

1. **One model trained on everything.** Best for a live deployment. For a replay, it is leakage: a replayed June 2018 order would be scored by a model that had seen July's outcomes.
2. **The walk-forward models.** One model per month, trained at that month's cut-off with the protocol's purge, embargo and calibration split. The model in service at instant `t` is the latest whose month started at or before `t`. A replay therefore shows exactly the scores the holdout evaluated.

## Options considered for explanations

1. **SHAP.** It is general, but for a linear model it is a slower way to compute what can be calculated exactly. With a background sample it is also an estimate.
2. **Exact contributions to the log-odds.** Each feature's term, measured from the average training order: `w * (x - mean) / scale` for a numeric feature, plus its missing-indicator term, and the level's weight minus the frequency-weighted mean weight for a categorical feature. They sum exactly to the log-odds minus the reference log-odds. The calibration is monotone, so a feature that raises the log-odds always raises the probability.

## Decision

Option 3 for the artefact, option 2 for serving, option 2 for explanations. The artefacts and a manifest of their SHA-256 hashes are committed under `ml/models/`. CI checks that the files match the manifest, and the API refuses to start if they do not. `GET /api/v1/models/current?moment=&at=` reports the model in service and its holdout result, including whether it passed the protocol's test.

## Consequences

- Only the chosen configuration can be exported. If retraining ever selects gradient boosting, this decision has to be revisited: ONNX or a tree dump, and SHAP's tree explainer for explanations.
- 24 files of about 9 KB each are committed. They are derived from CC BY-NC-SA data, so the manifest carries that licence and the attribution.
- The served model for a live deployment, trained on everything, is a separate release that does not exist yet. The replay doesn't need it.
- An explanation is relative to the average training order of that month's model, so the same order can have different contributions under two monthly models. The shipment view must say which model version produced an explanation.
