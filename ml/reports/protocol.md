# Validation protocol

Fixed on 22 December 2026, before any model was fitted, and committed with the [leakage audit](leakage-audit.md). The commit that adds this file is the evidence. Any later change is a new, dated section at the end that says what changed and why. Earlier text is not edited.

## 1. What is predicted

For every order in the scored population of a moment (`ordered`, `handed_to_carrier`; see the audit, section 3): the probability that it is **not delivered by the end of its promised day**. One model per moment.

## 2. Time

Each order is placed on the time axis by its **moment time**: the purchase time for `ordered`, the handover time for `handed_to_carrier`. A "day" is the calendar day of the moment time, as recorded in the data.

## 3. Folds

Every evaluation window `[S, E)` is scored by a model trained at cut-off `C = S − 7 days`:

- **Purge.** Training rows are scored-population orders whose label was known by `C` (`label_known_at ≤ C`), whatever their moment time.
- **Embargo.** Seven days between the cut-off and the first order evaluated, as for a model retrained weekly and deployed a week later.
- **Calibration split.** Inside the training rows, ordered by moment time, the most recent 15% calibrate and the rest fit the model. The most recent data is the closest to the deployment period.
- **Features** for every row, training or evaluation, are computed as of that row's own moment time (the audit, section 5).

**Development folds:** eight, one per calendar month from September 2017 to April 2018 (`S` = the first of the month, `E` = the first of the next), each trained with its own cut-off. They span Black Friday 2017 and the surge of February and March 2018.

**Final holdout:** moment times from 1 May 2018 to the end of the population (promises up to 31 August 2018). It contains the truckers' strike, the collapse of the late rate in June and its rise in August. It is scored **walk-forward**: one model per calendar month, each trained at that month's cut-off, as a deployment that retrains monthly would be.

## 4. Metrics

**Primary: recall inside a daily review budget of 50.** For each day, the 50 orders with the highest predicted probability among those reaching the moment that day are "reviewed". Recall is the share of all late orders in the window that were reviewed. Days with 50 or fewer orders review everything.

Secondary, reported for every model:

- precision of the same 50-a-day review list;
- average precision (area under the precision-recall curve);
- Brier score and log loss;
- expected calibration error over 15 equal-count bins;
- lead time: for late orders that were reviewed, hours from the moment time to the end of the promised day (median and 10th percentile).

Uncertainty: 95% intervals from 1,000 bootstrap resamples of days.

Slices, reported on the holdout: month, destination region (North, North-east, Centre-west, South-east, South), same-state against cross-state shipping, and the ten largest product categories.

Sensitivity, reported on the holdout: the same metrics with never-delivered orders removed from the evaluation set.

## 5. Candidates

| Name | What |
|---|---|
| `always_on_time` | Probability equal to the training late rate for every order. The review list is then arbitrary; ties are broken by a fixed random order |
| `lead_time` | A rule: rank by slack. At `ordered`, the promised window in days (shorter is riskier). At `handed_to_carrier`, the time left from handover to the end of the promised day |
| `logistic` | Logistic regression on the full feature set: numeric features standardised, categorical features one-hot encoded, L2 penalty `C` in {0.1, 1.0} |
| `gbm` | scikit-learn `HistGradientBoostingClassifier` on the full feature set. Grid: `learning_rate` in {0.05, 0.1}, `max_leaf_nodes` in {15, 31}, `min_samples_leaf` in {50, 200}, `max_iter` 300, no early stopping, `random_state` 0 |

Each learned candidate is calibrated with both **isotonic** and **sigmoid** (Platt) regression on the calibration split. The calibration method is part of the configuration being chosen.

## 6. How the model is chosen

On the development folds only:

1. For each configuration (candidate, hyperparameters, calibration method), compute the primary metric on each of the eight folds and take the mean.
2. Choose the configuration with the highest mean.
3. If another configuration is within 0.5 percentage points of it, choose the one among those with the lowest mean Brier score.

The rule is applied separately for each moment. The chosen configuration and the three baselines are then scored on the holdout **once**, and the results are committed whatever they show. No configuration is changed after the holdout has been scored.

## 7. From probability to action

The review budget ranks orders. Separately, the console decides when an action is worth taking with an expected-value rule, not a tuned threshold:

> act when `P(late) × cost of a late delivery × share of that cost the action recovers > cost of the action`

The three amounts are business assumptions, kept in a configuration file, stated as assumptions, and set before the holdout is scored. The threshold follows from them. The holdout report shows how the number of actions and the expected saving change if each assumption is halved or doubled. Calibration is what makes this rule meaningful, which is why calibration error is reported for every model.

## 8. What would count as failure

The chosen model fails if, on the holdout, the 95% bootstrap interval for its recall inside the review budget minus `lead_time`'s includes zero (the same resampled days for both). That result would be published as it is.

## Addendum, 22 December 2026: before the holdout is scored

Written after model selection on the development folds ([selection.md](selection.md)) and before any holdout order was scored. The commit that adds this section is the evidence. Nothing above is changed. The primary result and the failure criterion of section 8 stay exactly as they were.

### A. The expected-value assumptions are fixed

Section 7 asked for three business assumptions to be set before the holdout. They are in [`config/decision.toml`](../../config/decision.toml): a late delivery costs **R$40**, an intervention recovers **30%** of that cost, and an intervention costs **R$3**. These are assumptions: nothing in the Olist data prices a late delivery. The threshold follows from them: act when P(late) > 3 / (40 × 0.3) = **0.25**. The rule is `driftline.ml.decision`.

Reported on the holdout for each model: actions, late orders among them, the saving the model expects (the sum over acted orders of p × 40 × 0.3 − 3) and the saving realised against the outcomes (the same with the outcome in place of p), for the base case and with each assumption halved and doubled, one at a time. A recovered share is capped at 1.

### B. "The three baselines" in section 6

Section 5 defines two baselines, `always_on_time` and `lead_time`, and section 6 says "the three baselines". The holdout scores those two and, as the third comparison, the **best gradient-boosting configuration**, chosen by the rule of section 6 restricted to that family (`choose(results, family="gbm")`) on the same development results. At `ordered` that is `gbm(learning_rate=0.05,max_leaf_nodes=15,min_samples_leaf=50)/isotonic`; at `handed_to_carrier`, `gbm(learning_rate=0.05,max_leaf_nodes=15,min_samples_leaf=200)/isotonic`. It is reported because on the development folds it had a better Brier score and calibration error than the chosen logistic model, though lower recall.

### C. A secondary variant: prior shift to the recent late rate

On the development folds the chosen model's mean probability follows the late rate of its calibration split, which lags the month being scored: in March 2018 at `ordered`, 7.2% predicted against 20.8% observed. This variant tries to correct that and is reported **beside** the primary result, never instead of it:

> logit(p′) = logit(p) + logit(r) − logit(r₀)

where p is the chosen configuration's calibrated probability, r is the order's `global_late_rate_14d` feature (the late rate of every outcome known in the 14 days before its moment; if it is missing, p is kept), r₀ is the late rate of the calibration split, and rates are clipped to [0.005, 0.995]. The code is `driftline.ml.models.prior_shift`. Nothing in it was tuned: the 14-day window is the existing feature's.

**Measured on the development folds before writing this section, it does not help on average.** Mean Brier went from 0.0958 to 0.0970 at `ordered` and from 0.0868 to 0.0870 at `handed_to_carrier`; mean calibration error from 0.065 to 0.067 and from 0.064 to 0.063. Recall was unchanged, as expected from a shift that is almost the same for every order of a day. It helped while the late rate rose into the March 2018 surge (Brier 0.178 to 0.173 at `ordered`) and hurt after the turn in April (0.061 to 0.071). The reason: a label is known only at the end of the promised day, so the freshest known outcomes belong to orders placed about three weeks earlier. A correction driven by outcomes cannot move faster than that, and overshoots at turning points.

**Prediction, written before scoring:** on the holdout the variant will hurt most in June 2018, when the late rate falls sharply after the truckers' strike while the recent known outcomes are still the strike's.

### D. How the holdout is reported

- **Headline:** every holdout order scored by its month's model (section 3), pooled across the months. Recall inside the budget, with a 95% interval from 1,000 bootstrap resamples of days (seed 0), and the same for every other metric of section 4.
- **Failure criterion (section 8):** the paired bootstrap of the chosen configuration's recall minus `lead_time`'s, on the same resampled days. Applied to the primary result only.
- **Slices:** the review list is the pooled daily top 50. A slice's recall is the share of its late orders that were on that list. Each slice also reports its order count, late rate, mean predicted probability, and Brier score. Regions are Brazil's five official regions by the customer's state. The ten largest categories are the ten with the most holdout orders.
- **Sensitivity:** the headline metrics with never-delivered orders removed from the evaluation set (the models are not refitted).
- **Once:** the holdout command refuses to run without a committed `selection.json`, and refuses to overwrite an existing holdout report.
