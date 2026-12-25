# Model card: late-delivery risk

The tables on this page are generated from [`holdout.json`](holdout.json) by `python -m driftline.ml.holdout render`, and CI fails if they drift from it. The prose around them is written by hand. Full results: [holdout.md](holdout.md). How the model was chosen: [selection.md](selection.md) and the [validation protocol](protocol.md).

## What it predicts

For an order of the Olist marketplace, the probability that it is **not delivered by the end of its promised day**. There is one model per moment:

- **`ordered`**: scored when the customer pays.
- **`handed_to_carrier`**: scored when the seller hands the parcel to the carrier.

Orders handed over after their promised day are already late. A rule flags them; the model does not score them. Which orders each moment scores, and why, is in the [leakage audit](leakage-audit.md), section 3.

**Intended use.** Ranking a daily review list of 50 orders for an operations person in the Driftline console. The probability is shown beside the order, and a person decides what happens.

**Not intended for:** acting on customers or sellers automatically, judging individual sellers, or anything commercial. The data's licence (CC BY-NC-SA 4.0) does not allow commercial use.

## The model

`logistic(C=0.1)/sigmoid` at both moments: logistic regression on 30 features, with numeric features standardised and categories one-hot encoded, an L2 penalty, and Platt (sigmoid) calibration on the most recent 15% of the training rows. The features cover the order (promise length, price, freight, weight, category, payment), the route (states, distance), the seller's recent record, the destination's recent late rate, and system-wide recent load and transit times. Every feature is computed as of the order's own moment and checked against the as-of reference view.

The model is retrained every month on every order whose label was known by the cut-off, seven days before the month starts. It was chosen from 20 calibrated configurations on eight development months by the protocol's pre-registered rule, which picks the best mean recall inside the review budget.

## Results on the final holdout

May to August 2018, scored once, each month by the models trained at its own cut-off. Intervals are 95%, from resampling days. "constant" is the training late rate given to every order.

<!-- generated:headline -->
| Moment | Holdout orders (late) | Recall at 50 a day: chosen | lead_time | Difference (95% interval) | Section 8 | Brier: chosen | constant | Calibration error: chosen |
|---|---:|---:|---:|---|---|---:|---:|---:|
| `ordered` | 23,625 (1,386) | 0.359 | 0.302 | 0.058 (-0.002 to 0.121) | **fails** | 0.0594 | 0.0566 | 0.042 |
| `handed_to_carrier` | 23,920 (1,228) | 0.446 | 0.335 | 0.112 (0.026 to 0.168) | passes | 0.0502 | 0.0499 | 0.041 |
<!-- /generated:headline -->

**At handover, the model works.** With 50 reviews a day it finds about 45% of the orders that will be late, against about a third for the slack rule. The interval for the difference lies above zero.

**At purchase, the model fails its own pre-registered test.** It is ahead of the slack rule, but the interval for the difference includes zero, so the protocol counts this as a failure, and it is published as one. Its recall here is also well below its development-fold mean. Product consequence: the console should lead with the handover score and present the purchase-time score as a weaker early signal.

**Its probabilities are no better than a constant.** At both moments the chosen model's Brier score is no lower than giving every order the training late rate. It ranks orders well and states their probabilities poorly. The reliability diagrams below show the problem: the riskiest orders are predicted far more likely to be late than they turn out to be.

![Reliability diagrams on the holdout](holdout-calibration.svg)

The cause is visible in the monthly table of [holdout.md](holdout.md). Each model is calibrated on the most recent known outcomes, and in this period those carried the surge of early 2018. May's models were calibrated on a late rate of about 21% and then scored a month that ran at about 8%.

## The expected-value rule does not pay with these probabilities

The console's rule is to act when P(late) × R$40 × 30% > R$3, that is above 0.25 ([assumptions](../../config/decision.toml), fixed before scoring). The rule takes the probability at face value. Under the base assumptions:

<!-- generated:decision -->
| Moment | Series | Actions | Late among them | Share late | Expected saving | Realised saving |
|---|---|---:|---:|---:|---:|---:|
| `ordered` | chosen | 1,199 | 202 | 0.168 | R$ 1,755 | -R$ 1,173 |
| `ordered` | chosen_prior_shift | 384 | 42 | 0.109 | R$ 640 | -R$ 648 |
| `ordered` | best_gbm | 1,658 | 222 | 0.134 | R$ 1,983 | -R$ 2,310 |
| `handed_to_carrier` | chosen | 1,137 | 256 | 0.225 | R$ 2,401 | -R$ 339 |
| `handed_to_carrier` | chosen_prior_shift | 473 | 130 | 0.275 | R$ 978 | R$ 141 |
| `handed_to_carrier` | best_gbm | 2,242 | 405 | 0.181 | R$ 4,367 | -R$ 1,866 |
<!-- /generated:decision -->

For the rule to break even, at least a quarter of the orders it acts on have to turn out late. For the chosen model, fewer than a quarter do, at both moments, so it expects a saving and realises a loss. This is the practical cost of the calibration problem above. Until the probabilities are trustworthy, **the console uses the score to rank its review list and triggers nothing from the threshold.** The halved and doubled assumptions in [holdout.md](holdout.md) do not change the sign for the chosen model.

## The pre-registered secondary: prior shift

The addendum to the protocol pre-registered a shift of the probabilities toward the late rate of the most recent known outcomes. On the development folds it did not help on average, and the addendum predicted it would hurt most in June 2018. By month:

<!-- generated:shift -->
| Moment | Month | Late rate | Mean p: chosen | Mean p: shifted | Brier: chosen | Brier: shifted |
|---|---|---:|---:|---:|---:|---:|
| `ordered` | 2018-05 | 0.077 | 0.179 | 0.067 | 0.0818 | 0.0711 |
| `ordered` | 2018-06 | 0.019 | 0.069 | 0.068 | 0.0242 | 0.0257 |
| `ordered` | 2018-07 | 0.046 | 0.061 | 0.017 | 0.0439 | 0.0442 |
| `ordered` | 2018-08 | 0.102 | 0.054 | 0.059 | 0.0946 | 0.0956 |
| `handed_to_carrier` | 2018-05 | 0.073 | 0.177 | 0.069 | 0.0776 | 0.0667 |
| `handed_to_carrier` | 2018-06 | 0.020 | 0.048 | 0.050 | 0.0201 | 0.0214 |
| `handed_to_carrier` | 2018-07 | 0.033 | 0.053 | 0.016 | 0.0308 | 0.0305 |
| `handed_to_carrier` | 2018-08 | 0.081 | 0.054 | 0.065 | 0.0719 | 0.0713 |
<!-- /generated:shift -->

The prediction held: June is the month where the shift hurt most, because the most recent known outcomes still carried the truckers' strike while the late rate collapsed. Pooled over the holdout, though, the shift improved both Brier score and calibration error at both moments ([holdout.md](holdout.md)), mostly through a large gain in May. That is the opposite of its development-fold average. Two periods that disagree are not evidence for adopting it. The shift stays a reported secondary, and the primary model is unchanged.

## Where it does worst

The review list is shared across all orders, so the model decides where the 50 daily reviews go. It sends them to long, cross-state routes and misses late orders that stay within one state, which the slack rule catches better:

<!-- generated:shipping -->
| Moment | Shipping | Orders | Late rate | Recall: chosen | Recall: lead_time |
|---|---|---:|---:|---:|---:|
| `ordered` | cross state | 13,670 | 0.054 | 0.547 | 0.189 |
| `ordered` | same state | 9,955 | 0.065 | 0.144 | 0.431 |
| `handed_to_carrier` | cross state | 13,943 | 0.053 | 0.589 | 0.158 |
| `handed_to_carrier` | same state | 9,977 | 0.049 | 0.228 | 0.605 |
<!-- /generated:shipping -->

The South-east region, where most orders go, shows the same pattern in [holdout.md](holdout.md). The two rankers are complementary, which suggests combining them. But the holdout has now been used, and Olist has no later untouched period. Any such change could only be shown on the development folds and would have to be reported that way.

## Drift and retraining

A separate study on the development months, December 2017 to April 2018, so the holdout stays scored once: [drift.md](drift.md). It froze the November model and compared it with the same configuration retrained each month, under an alarm rule fixed before it ran. The rule alarmed in nearly every week, so on this data it does not separate a drifting model from a steady one. Retraining lowered the Brier score in two of the four months and raised it in the other two. The console shows the same rule on the replay as a live watch, beside that verdict. Monthly retraining is a scheduled workflow that opens a pull request; nothing is deployed by it.

## Limits

- **The data stops in 2018, and the holdout is four months** that include a national truckers' strike. Treat the intervals as the uncertainty within this period, not a forecast for any other.
- **The review budget is an assumption.** At 50 a day, recall depends on daily volume, which grew through the period.
- **The decision costs are assumptions, not measurements.** Nothing in the data prices a late delivery or an intervention, or shows that an intervention works.
- **Never-delivered orders count as late.** Removing them leaves the chosen model's recall at purchase unchanged and raises the slack rule's, so the gap at purchase narrows further. At handover the model stays clearly ahead. See the sensitivity tables in [holdout.md](holdout.md).
- **Explanations are exact for this model and for nothing more.** Each score carries its three largest per-feature contributions to the log-odds, measured from the average training order ([decision record 3](../../docs/adr/0003-serve-the-model-as-numbers-with-exact-explanations.md)), and the console shows them. They say what moved this model's score, not what causes a delivery to be late.
- **Regions.** Customers in the North and North-east get higher predicted risk, so a larger share of their late orders reach the review list. The North-east also has the highest late rate. The data has no attributes of customers as people, so no other fairness slice is possible.

## Data

The *Brazilian E-Commerce Public Dataset by Olist*, version 2, under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). This card, the reports and any model trained on the data are shared under the same licence, with this attribution.
