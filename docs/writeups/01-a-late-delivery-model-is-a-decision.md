# A late-delivery model is a decision, not a score

*Draft. Every number links to the committed report it comes from.*

An operations team can look closely at about fifty shipments a day. Which fifty? That is the
whole problem, and it is a smaller problem than "predict late deliveries". Holding on to the
smaller version changed almost every choice in [Driftline](../../README.md), from how the
label is defined to what the console is allowed to do with the score.

The data is the public Olist dataset: about 100,000 real, anonymised orders from a Brazilian
marketplace, 2016 to 2018. A delivery is late if it has not arrived by the end of its promised
day.

## The label tells you when you may know it

"Late" is known at the end of the promised day, not when the parcel finally arrives. That
sounds like pedantry until you build training data. If an order promised for 10 March is
still in transit on the 11th, you know it is late on the 11th, even if it arrives on the 30th.
If you wait for the delivery, your most recent training labels are biased towards orders that
arrived quickly, and the model learns that the recent past was punctual.
([Decision record 2](../adr/0002-label-known-at-the-end-of-the-promised-day.md))

The same question, "when could I have known this?", applies to every column. Olist ships a
reviews table, and the review score is very predictive of a late delivery. It is also written
after the delivery, or after the promised date when the parcel is late. Even "has this order
been reviewed yet?" leaks the answer, because the survey is sent at delivery or at the promised
date, whichever comes first. A model fed anything from that table would look excellent in
validation and be useless in production.
([The leakage audit](../../ml/reports/leakage-audit.md))

So every source column is registered with when it becomes known. A reference "as-of view"
rebuilds the world as it stood at any instant. The fast feature code must produce exactly what
that view says, and an architecture check refuses feature code that even names a forbidden
column. The property tests found two bugs in the reference view itself before any model was
trained, and the equivalence test on real data found a third: handovers recorded before their
own purchase, through which features could see orders that did not exist yet.
([Postmortem 1](../postmortems/0001-two-bugs-in-the-leakage-guard.md))

## Decide how you will judge the model before you have one

The validation protocol was written and committed before any model was trained
([protocol](../../ml/reports/protocol.md)):

- Eight expanding-window development folds, with a seven-day embargo between each cut-off and
  the first order scored, as for a model retrained weekly and deployed a week later.
- The metric that matters: **recall of late deliveries within 50 reviews a day**. Brier score
  and calibration are reported beside it, because the probabilities would feed a decision.
- The bar to clear: not "beat always-on-time", which is easy, but beat the obvious rule,
  ranking by slack to the promised date.
- A final holdout, May to August 2018, scored **once**, each month by the model trained at its
  own cut-off. The scoring command refuses to run twice.

A dated addendum fixed the decision rule's assumptions and the secondary comparisons before
the holdout was scored.

## The result: half a pass

Scored at the moment the parcel is handed to the carrier, the chosen model (a regularised
logistic regression, calibrated) found **44.6%** of late deliveries with 50 reviews a day,
against **33.5%** for ranking by slack. The 95% interval for the difference, from resampling
days, is 0.026 to 0.168. It passes the pre-registered test, with a median warning of 348 hours
before the promised day ends.

Scored at purchase, it found 35.9% against 30.2%. The interval for the difference is −0.002 to
0.121, so it **fails** the same test. The protocol said that counts as a failure, so the model
card reports it as one. ([The holdout](../../ml/reports/holdout.md))

## The probabilities did not deserve trust

On Brier score, the model's probabilities at handover were no better than predicting the
average late rate for every order: 0.0502 against 0.0499. The reason shows month by month.
The handover model for May 2018 was calibrated on weeks with a late rate of 20.6%, then met a
month at 7.3%: it predicted 17.7% on average. Across the development months the late rate
swung between 6% and 21%. A
calibration fitted on one stretch of weeks is stale a few weeks later.
([Drift study](../../ml/reports/drift.md))

That matters because a probability is only useful if someone acts on it. The protocol fixed a
simple expected-value rule in advance: act when P(late) × R$40 × 30% > R$3, that is above
0.25. On the holdout, at handover, the rule **expected to save R$2,401 and lost R$339**.
Halving or doubling each assumption does not change the sign.
([Model card](../../ml/reports/model-card.md))

A pre-registered variant that shifts the probabilities to the recent late rate calibrated
much better: calibration error 0.013 against 0.041. Its rule made R$141. It is reported beside
the chosen model, not swapped in. Choosing it after seeing the holdout would turn the holdout
into another development fold.

## So the product ranks, and triggers nothing

Driftline's console uses the score for what the holdout showed it can do. It ranks open
shipments, and each dataset midnight it opens a case for the day's 50 highest-risk ones, the
budget the model was tested on. Nothing in the product fires because a probability crossed a
threshold. The model card's first screen says why, and the console shows each model's holdout
result, pass or fail, beside its scores.

That is a less impressive demo than "the AI flags late deliveries and fixes them". It is the
one the evidence supports.

## Monitoring that fires every week is not monitoring

A drift monitor with a sensible-looking rule (score PSI above 0.2, or observed over predicted
late rate outside 0.67 to 1.5) alarmed in 19 of 21 weeks at purchase and 21 of 21 at handover.
Here it cannot tell drift from the ordinary weekly noise of a marketplace. Retraining monthly
lowered the Brier score in two of four months and raised it in the other two. Both results are
in the report, because "we retrain monthly" is not, by itself, an improvement.

## What I would take to the next model

- **Write the label's "known at" before the features.** Most leakage is a timing bug.
- **Name the decision and its capacity first.** "Recall at 50 a day" makes a model comparable to
  the rule a team would otherwise use. AUC would not have shown the purchase-time failure as
  plainly.
- **Pre-register, then report the misses.** The failing half of this result is the most useful
  part of it.
- **Let the evidence change the product.** A calibrated-looking probability is a promise. If it
  does not keep it on held-out data, rank with it and decide nothing with it.
