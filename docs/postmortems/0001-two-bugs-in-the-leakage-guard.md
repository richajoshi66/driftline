# Two bugs in the leakage guard, caught by its own property tests

Date: 2026-12-22. Impact: none; both were caught before any model was trained.

## What happened

The as-of view (`driftline.ml.asof`) and its checker, `assert_known_at`, were written together with two Hypothesis property tests: no snapshot shows anything from after its instant, and no order sees its own outcome at its scoring moment. On the first run, both properties failed, for two different reasons.

**1. The checker judged a value by its own date, not by when it became known.** It rejected any timestamp later than the snapshot instant. But a promised delivery date is a future date that is known at checkout, and so is a seller's handover deadline. Hypothesis produced an order purchased on 1 January with a promise of 3 January, viewed on 1 January, and the checker called it a leak. The correct rule is that a value is legitimate when its `known_from` moment is at or before the instant, whatever the value itself says.

**2. The outcome column landed on the wrong rows.** The snapshot filtered orders by purchase time, kept pandas' original row labels, and then attached the `late` column as a Series built on a fresh 0-to-n index. pandas aligned the two by label, so outcomes were attached to the wrong orders or dropped. Hypothesis needed two orders where only the second was visible to show it.

## Why it matters

Bug 2 is the dangerous kind. It would not have raised an error: it would have quietly shuffled which past outcomes each order's features were computed from. A model trained on that would look plausible and be subtly wrong.

## What changed

- `assert_known_at` now checks each event column against its `known_from` column and fails loudly when it cannot tell when a value became known.
- The snapshot resets the index before attaching the outcome, with a comment saying why.
- Two example tests pin the cases Hypothesis found: `test_a_promise_in_the_future_is_legitimate_because_it_is_known_from_purchase` and `test_items_of_an_order_not_yet_placed_are_caught`.

## Lesson

Write the reference definition and the property tests before the fast code that depends on them. Here the property tests found bugs in the reference itself, which is exactly the code everything else will be checked against.
