# Drift in early 2018: what a monitor saw, and what retraining did

Rendered from `drift.json` by `python -m driftline.ml.drift render`. The study is fixed in [`driftline/ml/drift.py`](../../apps/api/src/driftline/ml/drift.py).

**Development months only** (December 2017 to April 2018). The holdout, with the truckers' strike, was scored once and is not scored again; these months were already used to choose the model, so this is a study of monitoring and retraining, not a new estimate of performance.

A model trained once at 1 December 2017 (**frozen**) scores every order to the end of April, beside the same configuration retrained at each month's cut-off (**retrained**). Each week a monitor computes, from what is known at the week's end, the score PSI against the frozen model's calibration split (alarm above 0.2) and, on orders of the last 28 days whose label is already known, the observed late rate over the predicted one (alarm outside 0.67 to 1.50, with at least 200 labels).

## ordered

Configuration `logistic(C=0.1)/sigmoid`, frozen at cut-off 2017-11-24; late rate of its calibration split 5.7%.

- The monitor alarmed in **19 of 21 weeks**, the first in the week of 2017-12-04. The first week whose true late rate was outside the band, known only in hindsight: 2017-12-04.
- Retraining each month lowered the Brier score in **2 of 4 months** after the first (2018-02, 2018-03) and raised it in 2018-01, 2018-04.

| Month | Orders | Late rate | Brier, frozen | Brier, retrained | Calibration error, frozen | Calibration error, retrained |
|---|---:|---:|---:|---:|---:|---:|
| 2017-12 | 5,620 | 9.2% | 0.0854 | 0.0854 | 0.043 | 0.043 |
| 2018-01 | 7,187 | 7.2% | 0.0674 | 0.0728 | 0.028 | 0.078 |
| 2018-02 | 6,625 | 15.0% | 0.1382 | 0.1301 | 0.104 | 0.075 |
| 2018-03 | 7,168 | 20.8% | 0.1908 | 0.1781 | 0.163 | 0.136 |
| 2018-04 | 6,919 | 6.2% | 0.0572 | 0.0605 | 0.032 | 0.065 |

| Week | Orders | Late rate | Mean p, frozen | Mean p, retrained | PSI | Matured labels | Observed / predicted | Alarm |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 2017-12-04 | 1,663 | 12.1% | 4.4% | 4.4% | 1.17 | 0 | - | score PSI 1.17 > 0.2 |
| 2017-12-11 | 1,396 | 7.6% | 5.0% | 5.0% | 0.24 | 0 | - | score PSI 0.24 > 0.2 |
| 2017-12-18 | 970 | 7.8% | 5.6% | 5.6% | 0.02 | 270 | 1.29 | - |
| 2017-12-25 | 872 | 5.1% | 6.0% | 6.0% | 0.06 | 639 | 1.71 | observed/predicted 1.71 outside 0.67-1.50 |
| 2018-01-01 | 1,371 | 5.5% | 6.5% | 17.2% | 0.08 | 403 | 1.15 | - |
| 2018-01-08 | 1,771 | 5.8% | 4.7% | 14.9% | 0.70 | 236 | 0.91 | score PSI 0.70 > 0.2 |
| 2018-01-15 | 1,734 | 8.4% | 4.2% | 14.1% | 1.68 | 303 | 0.62 | score PSI 1.68 > 0.2; observed/predicted 0.62 outside 0.67-1.50 |
| 2018-01-22 | 1,566 | 8.6% | 4.3% | 14.3% | 1.26 | 451 | 0.62 | score PSI 1.26 > 0.2; observed/predicted 0.62 outside 0.67-1.50 |
| 2018-01-29 | 1,571 | 7.1% | 4.6% | 10.4% | 0.65 | 753 | 1.19 | score PSI 0.65 > 0.2 |
| 2018-02-05 | 1,553 | 9.3% | 4.4% | 6.0% | 1.29 | 1,027 | 1.49 | score PSI 1.29 > 0.2 |
| 2018-02-12 | 1,611 | 13.7% | 4.7% | 6.9% | 0.59 | 642 | 1.58 | score PSI 0.59 > 0.2; observed/predicted 1.58 outside 0.67-1.50 |
| 2018-02-19 | 1,735 | 20.1% | 4.8% | 9.4% | 0.52 | 732 | 1.64 | score PSI 0.52 > 0.2; observed/predicted 1.64 outside 0.67-1.50 |
| 2018-02-26 | 1,881 | 27.6% | 4.4% | 8.1% | 1.09 | 574 | 1.26 | score PSI 1.09 > 0.2 |
| 2018-03-05 | 1,633 | 26.4% | 4.3% | 7.3% | 1.54 | 991 | 2.22 | score PSI 1.54 > 0.2; observed/predicted 2.22 outside 0.67-1.50 |
| 2018-03-12 | 1,589 | 23.5% | 4.5% | 6.8% | 1.00 | 1,297 | 3.38 | score PSI 1.00 > 0.2; observed/predicted 3.38 outside 0.67-1.50 |
| 2018-03-19 | 1,708 | 13.8% | 4.6% | 7.1% | 1.11 | 1,588 | 5.53 | score PSI 1.11 > 0.2; observed/predicted 5.53 outside 0.67-1.50 |
| 2018-03-26 | 1,464 | 13.1% | 4.9% | 8.3% | 0.44 | 1,263 | 5.23 | score PSI 0.44 > 0.2; observed/predicted 5.23 outside 0.67-1.50 |
| 2018-04-02 | 1,586 | 8.8% | 5.2% | 14.3% | 0.27 | 1,376 | 4.15 | score PSI 0.27 > 0.2; observed/predicted 4.15 outside 0.67-1.50 |
| 2018-04-09 | 1,551 | 5.3% | 4.8% | 11.8% | 0.70 | 1,561 | 2.53 | score PSI 0.70 > 0.2; observed/predicted 2.53 outside 0.67-1.50 |
| 2018-04-16 | 1,665 | 5.3% | 4.5% | 12.0% | 1.08 | 1,349 | 2.20 | score PSI 1.08 > 0.2; observed/predicted 2.20 outside 0.67-1.50 |
| 2018-04-23 | 1,670 | 5.1% | 4.3% | 12.2% | 1.50 | 1,227 | 1.49 | score PSI 1.50 > 0.2 |

## handed_to_carrier

Configuration `logistic(C=0.1)/sigmoid`, frozen at cut-off 2017-11-24; late rate of its calibration split 4.7%.

- The monitor alarmed in **21 of 21 weeks**, the first in the week of 2017-12-04. The first week whose true late rate was outside the band, known only in hindsight: 2017-12-04.
- Retraining each month lowered the Brier score in **2 of 4 months** after the first (2018-02, 2018-03) and raised it in 2018-01, 2018-04.

| Month | Orders | Late rate | Brier, frozen | Brier, retrained | Calibration error, frozen | Calibration error, retrained |
|---|---:|---:|---:|---:|---:|---:|
| 2017-12 | 6,061 | 11.3% | 0.1043 | 0.1043 | 0.082 | 0.082 |
| 2018-01 | 6,999 | 6.1% | 0.0571 | 0.0612 | 0.034 | 0.075 |
| 2018-02 | 6,534 | 12.5% | 0.1169 | 0.1017 | 0.097 | 0.035 |
| 2018-03 | 7,157 | 21.6% | 0.2009 | 0.1853 | 0.185 | 0.159 |
| 2018-04 | 6,977 | 6.8% | 0.0604 | 0.0629 | 0.040 | 0.073 |

| Week | Orders | Late rate | Mean p, frozen | Mean p, retrained | PSI | Matured labels | Observed / predicted | Alarm |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 2017-12-04 | 2,002 | 14.7% | 2.6% | 2.6% | 2.56 | 13 | 10.52 | score PSI 2.56 > 0.2 |
| 2017-12-11 | 1,625 | 10.9% | 3.2% | 3.2% | 2.25 | 213 | 7.31 | score PSI 2.25 > 0.2; observed/predicted 7.31 outside 0.67-1.50 |
| 2017-12-18 | 1,313 | 6.9% | 3.4% | 3.4% | 0.90 | 962 | 6.25 | score PSI 0.90 > 0.2; observed/predicted 6.25 outside 0.67-1.50 |
| 2017-12-25 | 686 | 4.4% | 4.4% | 4.4% | 0.19 | 1,647 | 4.61 | observed/predicted 4.61 outside 0.67-1.50 |
| 2018-01-01 | 985 | 4.5% | 4.2% | 16.0% | 0.12 | 1,007 | 3.12 | observed/predicted 3.12 outside 0.67-1.50 |
| 2018-01-08 | 1,629 | 4.7% | 3.1% | 13.6% | 1.47 | 680 | 2.17 | score PSI 1.47 > 0.2; observed/predicted 2.17 outside 0.67-1.50 |
| 2018-01-15 | 1,846 | 5.0% | 2.9% | 13.1% | 1.81 | 498 | 1.11 | score PSI 1.81 > 0.2 |
| 2018-01-22 | 1,596 | 8.2% | 3.1% | 13.2% | 1.88 | 752 | 1.24 | score PSI 1.88 > 0.2 |
| 2018-01-29 | 1,536 | 8.3% | 2.8% | 11.5% | 1.63 | 1,260 | 1.37 | score PSI 1.63 > 0.2 |
| 2018-02-05 | 1,703 | 5.7% | 2.8% | 8.5% | 2.36 | 1,763 | 1.78 | score PSI 2.36 > 0.2; observed/predicted 1.78 outside 0.67-1.50 |
| 2018-02-12 | 1,345 | 12.0% | 3.0% | 10.7% | 1.02 | 1,202 | 2.34 | score PSI 1.02 > 0.2; observed/predicted 2.34 outside 0.67-1.50 |
| 2018-02-19 | 1,741 | 14.7% | 2.8% | 11.9% | 1.43 | 1,357 | 2.80 | score PSI 1.43 > 0.2; observed/predicted 2.80 outside 0.67-1.50 |
| 2018-02-26 | 1,868 | 23.4% | 2.9% | 9.5% | 1.69 | 1,048 | 2.18 | score PSI 1.69 > 0.2; observed/predicted 2.18 outside 0.67-1.50 |
| 2018-03-05 | 1,741 | 28.6% | 2.9% | 5.4% | 1.15 | 1,477 | 3.74 | score PSI 1.15 > 0.2; observed/predicted 3.74 outside 0.67-1.50 |
| 2018-03-12 | 1,558 | 25.5% | 3.4% | 5.4% | 0.66 | 2,119 | 5.07 | score PSI 0.66 > 0.2; observed/predicted 5.07 outside 0.67-1.50 |
| 2018-03-19 | 1,761 | 17.4% | 3.2% | 5.7% | 1.14 | 2,438 | 7.54 | score PSI 1.14 > 0.2; observed/predicted 7.54 outside 0.67-1.50 |
| 2018-03-26 | 1,381 | 12.4% | 3.3% | 6.5% | 0.60 | 2,068 | 7.46 | score PSI 0.60 > 0.2; observed/predicted 7.46 outside 0.67-1.50 |
| 2018-04-02 | 1,746 | 11.3% | 3.8% | 17.1% | 0.32 | 2,046 | 5.62 | score PSI 0.32 > 0.2; observed/predicted 5.62 outside 0.67-1.50 |
| 2018-04-09 | 1,496 | 7.0% | 3.7% | 13.9% | 0.62 | 2,293 | 4.13 | score PSI 0.62 > 0.2; observed/predicted 4.13 outside 0.67-1.50 |
| 2018-04-16 | 1,643 | 5.2% | 3.2% | 12.9% | 1.29 | 2,072 | 2.94 | score PSI 1.29 > 0.2; observed/predicted 2.94 outside 0.67-1.50 |
| 2018-04-23 | 1,717 | 4.0% | 2.9% | 13.0% | 1.17 | 2,028 | 2.49 | score PSI 1.17 > 0.2; observed/predicted 2.49 outside 0.67-1.50 |

![Weekly late rate against the frozen and retrained models' mean probability](drift.svg)

## What this shows

**The monitor, as fixed before the run, does not separate the surge from ordinary weeks.** The score PSI against the model's own calibration split is above 0.2 in almost every week, including the quiet weeks of January and late April: the inputs this model uses (recent late and handover rates, seller history) move a lot from week to week, so a threshold that is conventional for slowly changing populations fires all the time here. An alarm that is always on carries no information.

**The labels arrive late.** A label is known only at the end of the promised day, about three weeks after a purchase, so the matured-label check sees the surge only after it has begun, and keeps alarming after it ends.

**Retraining helps during the surge and hurts after the turns.** A model retrained at a month's cut-off learns the late rate of the weeks before it: it caught up during February and March and overshot in January (after the Black Friday backlog) and in April (after the surge), the same lag the protocol's addendum found for the prior-shift correction. Retraining monthly is not a cure for drift that turns faster than labels arrive.

What would come next, and is not done here because it would be chosen after seeing these weeks: a PSI against the previous weeks rather than the training window, a sequential test on matured calibration, and features that react faster than labels (carrier scans, which Olist does not have).
