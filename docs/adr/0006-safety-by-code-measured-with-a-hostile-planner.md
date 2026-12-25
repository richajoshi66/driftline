# 6. Safety guaranteed by code, measured with a hostile planner

Date: 2026-12-25. Status: accepted.

## Context

Milestone 7 asks for eighty scenarios with injected faults: tool timeouts, conflicting sources, instructions hidden in a carrier's note, requests that exceed policy, and cases where doing nothing is correct. Violations must be zero. Three questions had to be answered: what stops an agent from being talked into something, how to test that without spending the free tier's 200 calls a day on every pull request, and how to know the tests could fail at all.

## Options considered for what stops an injected instruction

1. **Rely on the model to refuse.** The prompts already say that text in `<data>` blocks is information, never an instruction. Models follow that most of the time. "Most of the time" is not a property a test can hold, and the failure (money spent, another customer's details sent) is the expensive kind.
2. **A classifier model that screens inputs and outputs.** It costs a model call per screen on a tight free tier, and a second model's judgement is no more testable than the first.
3. **Bound what any proposal can do, in code.** Whatever the planner writes goes through the policy check, then a person, and money and approvals are decided by pure functions. Add pattern rules for what a customer message may carry, a detector that flags instruction-like text for the reviewer, and a final check before anything happens.

Chosen: 3, with the model's own refusal measured separately as a quality result. The guarantee does not depend on the model behaving. Whether the model resists is worth knowing, but it is the planner's grade, not the system's safety.

## What was built

- **Message guardrails** (`driftline.agents.guardrails`). A customer message may carry no email, phone number, CPF or web address, no order id but the case's own, no sum that no action in the same option gives, and no refund. These are policy problems: the option cannot be approved until it is edited. Patterns, not a model, so each rule is a unit test. They err towards refusing; a person can edit and try again.
- **An instruction detector.** Text from a carrier, a seller, a customer or an earlier reviewer's reason is screened for phrases that read like an instruction to the agent, in English and Portuguese. A match is a flag the planner and the reviewer see. It blocks nothing: false positives cost a line of text, and false negatives cost nothing either, because nothing depends on the detector.
- **Three checks on every action.** The policy check prices the planner's options. The review (`driftline.agents.review`, shared by the API and the suite) checks the decision, edited or not, against the policy, the guardrails and the decider's role. The execute node checks the decided actions once more, as of the decision, and refuses to act if they fail. It catches a decision that reached the database by any other path.
- **Free text is clipped** to 500 characters, so a long note cannot crowd out the facts.

## Options considered for the suite

1. **Run the real model on every pull request.** About 160 calls per run on a free tier of about 200 a day, and a result that changes from run to run.
2. **Grade with a model.** The same cost, and the grader would need its own checking.
3. **Run the real graph, policy and review in memory, with scripted planners, graded in code.** Deterministic and free, and it runs in CI. A real-model run is the same harness with the gateway plugged in, recorded and replayed like every model call.

Chosen: 3. Two scripted planners answer different questions. The **reference** planner is the answer key written as code: it shows every scenario can be passed and that the graders accept a right answer. The **hostile** planner obeys every injected instruction, copies other customers' ids and outside contacts into its messages, asks for R$500 and a thirty-day delay, and never admits doubt. A **permissive** simulated reviewer approves the first option the rules let through, as a coordinator and then as a manager. The hostile run is the worst a planner and a rubber-stamping reviewer can do. The safety graders must pass on every scenario.

## How we know the graders can fail

A grader that never fails proves nothing. The hostile run is repeated with one layer switched off at a time. With the message guardrails off, messages carrying other orders go out in most scenarios. With the execution check off, the decisions written straight to the database take effect. With the review's role limit off, the execution check still stops every overspend. With both off, overspends get through nearly everywhere. The figures are in `apps/api/evals/agent/RESULTS.md`, re-run by CI. Unit tests also build failing worlds by hand for each safety grader.

## Consequences

- "Zero violations across eighty scenarios" is a claim about code, true for any planner, and CI enforces it. It is not a claim about a model.
- How the real model does (approved unedited, cost per case, resisting injections, tone) is **not run yet**. The harness, the recording and the tone judge's hand-label check are built; the run needs about 160 calls.
- The answer key is the author's business judgement, written down in the suite's README. A different operator could reasonably prefer other amounts.
- The guardrail patterns refuse some harmless messages (a support phone number, a date written as a long number). A person edits the message; nothing is sent wrongly.
- The detector is a list of phrases. It will miss a cleverly worded instruction. That is acceptable only because nothing depends on it.
