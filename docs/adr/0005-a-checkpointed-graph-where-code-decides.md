# 5. Cases from a daily review list, run by a checkpointed graph in which code decides

Date: 2026-12-24. Status: accepted.

## Context

Milestone 5 turns a scored shipment into a case that an agent investigates, a person decides, and the system carries out. Four questions had to be answered: when a case opens, what runs the agent, who decides what, and how a pause that lasts hours survives a restart.

## Options considered for when a case opens

1. **A threshold on the probability.** The design's first sketch. On the holdout, the expected-value rule built on such a threshold lost money at both moments (model card), so a threshold would open cases the evaluation says are not worth opening.
2. **The daily review list.** At each dataset midnight, the `review_cases_per_day` (50) highest-risk open shipments without a case. This is the budget the model was evaluated against (recall within 50 reviews a day), so the console shows the measured operating point. A promised day that ends undelivered (`missed_promise`) and a handover after the promised day (`late_handover`) open a case at once: those are facts, not predictions.

## Options considered for orchestration

1. **A hand-written state machine over the `cases` table.** No dependency. But durable pause and resume, parallel branches that merge, and retry from the failed step would all be ours to write and to test.
2. **LangGraph with its PostgreSQL checkpointer.** `interrupt()` stops a run and the state is checkpointed after every step. A decision written hours later, by another process, resumes it with `Command(resume=...)`. Four investigation branches fan out and merge through reducers on the state. A spike verified pause and resume across two processes before any code depended on it.

## Who decides what

The model proposes and code decides. Triage, the investigation's retries and conflict flags, the price of each option, who may approve it, each action's idempotency key and the final state are code, with unit tests. The strong model writes two or three options; the policy check prices each one and refuses what breaks a rule, before a person sees it and again after a person edits it. The fast model writes the closing note, and code writes a plainer one if it fails. The design's table gives triage, investigation and execution the fast model too. Here they are code: each has a right answer, and on a free tier of about 200 calls a day, two calls per case is what lets a demo run at all.

## How the pause survives

- **No side effect before `interrupt()`.** On resume LangGraph runs the paused node again from its first line. `await_human` calls `interrupt()` first and writes only after it returns.
- **Every side effect is idempotent.** A node cut short by a crash runs again from its start. States are set, proposals replaced, and each action carries a key derived from the case and the action's position, which the outside world (`driftline.sim.outside`) honours once. A property test crashes before, after and between every action in every combination Hypothesis draws: each action happens exactly once.
- **A decision is written before it is delivered.** The decision endpoint locks the case row, checks the role and the policy again, and writes the decision with `resume_with` and a lease in one transaction. Then it resumes the graph. If the process dies in between, the lease expires and the drain delivers the decision. The graph's own `decision_id` says whether a decision was already consumed, so delivering it twice is harmless.
- **Leases, not locks held open.** Workers claim cases with `UPDATE ... WHERE id IN (SELECT ... FOR UPDATE SKIP LOCKED)`, which sets the lease in the same statement. A lease older than `agent_lease_seconds` belongs to a dead worker. A database test starts a separate process, kills it with `os._exit` straight after its first action took effect, and checks that a second agent finishes the case with each action done once.

## Consequences

- Nothing runs in the background. The scheduler's `POST /internal/tick` advances the world and then drains the agent's work: escalations, recoveries, blocked retries, and new cases within `agent_cases_per_day` (10 in any 24 wall hours) and `agent_cases_per_drain` (3). New cases are taken newest first, then the most severe, because a case investigated days after it opened would plan from stale facts. The review list opens 50 cases a day, so most of them are never investigated: they stay `opened`, and the console says the budget did not reach them. Visitors move the world but never spend model calls.
- Without a recording or a key the planner cannot run. The case stops at the plan, marked blocked for that model mode, and is retried when the mode changes; the checkpoint means the retry starts at the plan, not at triage. Until a run is recorded, a fresh checkout shows investigated cases blocked at the plan, and the README says so.
- Prompts carry no case ids or wall times, so the same case on a later pass of the replay makes the same request and its recording replays. `find_similar_cases` makes the planner's input depend on what people decided earlier in the same pass. That is the point of the tool, and it means a recording replays only after the same decisions. The scenario suite (milestone 7) controls that history.
- The agent investigates as of the moment the case opened, which keeps its requests replayable. Triage checks the world as it is now, so a shipment delivered in the meantime closes with no model call.
- When the replay loops, an epoch's cases go with its shipments. Their checkpoint threads stay in the database. They are keyed by case id, so nothing reads them again; purging them is left for later.
- Roles are not authenticated until guest sessions (milestone 9). The console says which role it acts as, and the policy is enforced for that role.
