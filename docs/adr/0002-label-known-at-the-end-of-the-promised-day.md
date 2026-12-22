# 2. Every label is known at the end of its promised day; features see an as-of view

Date: 2026-12-22. Status: accepted.

## Context

The model predicts whether an order will miss its promised date. Two things must be decided before any feature exists: when an order's outcome counts as known (for training cut-offs and for features built from other orders' outcomes), and how feature code is prevented from seeing anything that was not known when an order was scored.

## Options considered for "when is the label known"

1. **At delivery.** The natural choice, and biased. On-time orders are known about 10 days after purchase, late ones only after their promise (about 24 days). Measured on the data: the late rate of the last 30 days' orders reads 2.96% under this rule against a true 7.90% (averaged over weekly cut-offs, June 2017 to August 2018).
2. **At delivery for on-time orders, at the promise for late ones.** This is what is genuinely knowable at the earliest moment, and it carries exactly the bias above.
3. **At the end of the promised day, for every order.** Slightly later than necessary for on-time orders, and unbiased: the same delay applies to every outcome. It reads 8.26% on the same measurement. It lags the truth rather than under-counting it.

## Options considered for "how feature code is kept honest"

1. **Careful code and review.** No guarantee.
2. **A feature store with point-in-time joins** (Feast or similar). Built for this problem, but it brings a service and a registry to operate for one dataset, and it still needs the label-timing rule above to be expressed somewhere.
3. **A column registry, an as-of view as the reference definition, and checks.** The registry states when each column is known; `asof.snapshot(raw, labels, t)` is the slow, obviously correct definition of "known at `t`"; fast feature builders are tested against it; an architecture rule keeps forbidden column names out of feature code.

## Decision

Option 3 for the label and option 3 for the guard. See [the leakage audit](../../ml/reports/leakage-audit.md).

## Consequences

- Training at cut-off `C` uses only orders whose promise ended by `C`, so the most recent three to four weeks of orders are always missing from training. That is the honest cost of the rule, and the protocol's embargo adds a week to it.
- "Recent late rate" features lag by the length of the promise window. During a sudden disruption they react late. Features that react faster (handover delays, order volume, which are known immediately) carry that signal instead.
- The as-of view is too slow to call per order at training scale. Every fast feature must have an equivalence test against it, which is extra code to write and keep.
