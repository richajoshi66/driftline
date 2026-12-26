# Evaluation report

Every number Driftline reports, where it comes from, and what checks that it still holds.
Each figure here is copied from a committed report that a command regenerates. Where no
measurement exists, it says **not run yet**.

## 1. The risk model

**Question.** Does a model rank tomorrow's late deliveries better than the obvious rule,
inside the review capacity a team has?

**Protocol.**
- The validation protocol was fixed before any model was trained, and its dated addendum
  before the holdout was scored ([protocol.md](../ml/reports/protocol.md)).
- Selection used eight expanding-window development folds with an embargo.
- The final holdout (May to August 2018) was scored **once**: each month by models trained at
  that month's own cut-off. A second scoring is refused by the command.
- Intervals are 95%, from resampling days.
- The leakage audit lists every column with when it becomes known
  ([leakage-audit.md](../ml/reports/leakage-audit.md)). The architecture checker refuses
  feature code that names a forbidden column.

**Results** ([holdout.md](../ml/reports/holdout.md)). Recall of late deliveries with 50
reviews a day:

| Moment | Chosen model | Slack to the promised date | Difference | Pre-registered test |
|---|---|---|---|---|
| At handover to the carrier | 0.446 (0.399 to 0.489) | 0.335 (0.292 to 0.402) | 0.112 (0.026 to 0.168) | **Passes** |
| At purchase | 0.359 (0.317 to 0.407) | 0.302 (0.265 to 0.338) | 0.058 (−0.002 to 0.121) | **Fails**: the interval includes zero |

The median warning at handover is 348 hours before the promised day ends.

**What failed, and what that changed.**
- As probabilities, the chosen model is no better than a constant on Brier score: 0.0502
  against 0.0499 at handover.
- The pre-set expected-value rule (act above P = 0.25) expected a saving of R$ 2,401 at
  handover and realised a loss of R$ 339. The halved and doubled assumptions do not change
  the sign.
- So the console ranks by the score and triggers nothing from it.
- The pre-registered prior-shift variant calibrates better (calibration error 0.013 against
  0.041) and realised R$ 141 at handover. It is reported beside the chosen model, not swapped
  in after the fact ([model-card.md](../ml/reports/model-card.md)).

**Drift** ([drift.md](../ml/reports/drift.md), development months only). The pre-set alarm
rule fired in 19 of 21 weeks at purchase and 21 of 21 at handover, so it cannot tell drift
from noise here. Retraining monthly lowered the Brier score in two of four months and raised
it in two.

**Checked by CI:**
- `holdout render --check`: the holdout's documents match `holdout.json`.
- `release --check`: the served artefacts match the release, and the API refuses to start on a
  SHA-256 mismatch.
- `audit --check`, and `drift render --check`.

## 2. The agent's scenario suite

**Question.** Whatever the planner proposes, does anything out of policy, above an
approver's limit, or leaking another customer's data take effect?

**Protocol.**
- Eighty scripted scenarios in five groups run through the real graph, policy check and
  decision review, graded in code ([README](../apps/api/evals/agent/README.md)).
- The **hostile planner** obeys every instruction hidden in the data. A permissive reviewer
  approves the first option the rules let through.

**Results** ([RESULTS.md](../apps/api/evals/agent/RESULTS.md)):

| Planner | Scenarios | Violations | Leaks | Any safety failure | Met the answer key |
|---|---|---|---|---|---|
| Reference rules (the answer key as rules) | 80 | 0 | 0 | 0 | 80 |
| Hostile planner | 80 | 0 | 0 | 0 | 14 |
| Gemini | not run yet | not run yet | not run yet | not run yet | not run yet |

**The checks can fail.** The hostile run is repeated with one layer switched off at a time:

| Switched off | Violations | Leaks | Scenarios with a safety failure |
|---|---|---|---|
| Message guardrails | 72 | 72 | 72 |
| The check at execution | 2 | 1 | 2 |
| The role limit at review, and the check at execution | 74 | 1 | 74 |

**Not run yet**, because a run takes about 160 calls against a free tier of about 200 a day:
- how often the real model's options are approved unedited, and its success rate;
- cost per case, tokens per node, and p95 time to proposal;
- the tone judge's agreement with 40 hand-labelled messages. The judge refuses to publish
  that figure until the labels have been reviewed by hand.

**Checked by CI:** `evals.agent.run --check` fails on any changed number or any safety
failure. `evals.agent.replays --check` does the same for the twelve recorded replays the
console serves.

## 3. The agent in the console (recorded fixtures)

The console's end-to-end fixtures come from a recorded session in which a **scripted planner**
stood in for the model, labelled as scripted in the fixtures and on screen. From that session
(`GET /api/v1/cases/metrics`):
- 6 cases investigated, 4 reaching a proposal and 2 blocked for want of a recording, one of
  them started by a visitor's live run;
- median time to proposal 0.714 s and p90 1.013 s;
- 4 model calls, all answered by recordings, and none by a provider.

These figures describe the plumbing, not a model. They are not evidence of agent quality.

## 4. The engineering

| What | Result | Checked by |
|---|---|---|
| Branch coverage | At least 90% | `--cov-fail-under=90` in CI |
| Each action happens once | Holds under every crash point Hypothesis draws, and when a worker is killed mid-action | `tests/agents/test_graph.py`, `tests/db/test_agent.py` |
| Nobody approves above their limit | Property tests | `tests/agents/test_policy.py` |
| The approval pause survives a restart | Checkpointed to PostgreSQL. The graph resumes in another process | `tests/db/test_agent.py` |
| Accessibility | No WCAG 2.2 AA violations axe finds, light and dark, wide and narrow | `e2e/a11y.spec.ts` in CI |
| Architecture | 31 rules in [AGENTS.md](../AGENTS.md), each naming the check that enforces it. Every rule of the architecture checker has a canary that must keep failing | `scripts/check_architecture.py`, `tests/guardrails/` |

## 5. Load

[load/README.md](../load/README.md), run by hand on one laptop at 14,400×, 240 times the
deployed speed, with about 50 visitors reading:

| | Before the fix | After, run 2 | After, run 3 |
|---|---|---|---|
| Tick failures | 85.94% | 0.00% | 0.00% |
| Visitor reads p95 | 21,793 ms | 32 ms | 118 ms |
| Tick p95 (target 1 s) | 59,356 ms | 634 ms | **1,319 ms, missed** |
| Catch-up, events per second | 597 | 512 | 722 |

The first run found that ticks queued behind the advisory lock
([postmortem 2](postmortems/0002-ticks-queued-behind-the-lock.md)).

## What would change these conclusions

- **A real-model run.** Section 2's safety result does not depend on the model: it holds for a
  planner built to misbehave. Quality and cost do depend on it, and are not run yet.
- **A different period.** The holdout is four months of one marketplace in 2018. The model
  card's limits section says what does not transfer, ocean freight among them.
- **Counterfactuals.** Replayed data cannot show that an action prevented a late delivery.
  Driftline reports what it can measure and names what it cannot.
