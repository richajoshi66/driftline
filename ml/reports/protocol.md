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
