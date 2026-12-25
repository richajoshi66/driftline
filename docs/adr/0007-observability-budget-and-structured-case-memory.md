# 7. Traces, a cost ledger, a budget enforced before the call, and structured case memory

Date: 2026-12-25. Status: accepted.

## Context

Milestone 8 asks for tracing, a cost and latency dashboard, drift monitoring, case memory and monthly retraining. Four constraints shape it. The free Gemini tier allows about 200 calls a day, and running out mid-case is a 429 nobody planned for. No paid observability product is available. The demo must answer "what did this case cost and why did the agent do that" from the console. Every number shown must be one the system measured.

## Tracing

Options: (1) a vendor SDK such as Langfuse's, (2) OpenTelemetry with the generative-AI conventions, exported over OTLP, (3) the step journal alone.

Chosen: 2, with the journal kept. OpenTelemetry is vendor-neutral, and Langfuse, Grafana Tempo and most backends accept OTLP over HTTP, so the backend is a setting (`DRIFTLINE_OTEL_ENDPOINT`), not a dependency. Spans:

- FastAPI's own request span, tagged with the correlation id.
- `invoke_agent driftline` per run of a case.
- `node <name>` per graph node. A pause for approval ends its span without an error, because LangGraph's interrupt is control flow.
- `execute_tool <name>` per tool attempt.
- `chat <model>` per model call, with `gen_ai.*` attributes: provider, requested and responding model, token counts, plus whether a recording answered.

Spans carry identifiers and counts, never prompts or messages. Spans are created whether or not anything exports them, so each journal step records the trace id it ran under and the console shows it. With no endpoint set nothing leaves the process.

## The ledger and the budget

Each model step in `case_steps` now records its prompt version, its trace id and `replayed`: whether a recording answered (free) or a provider did. The daily budget (`DRIFTLINE_MODEL_CALLS_PER_DAY`, 150 against a quota of about 200) counts provider-answered steps in the last 24 hours of wall time, from that ledger, and refuses the call **before** it is made. Rejected alternatives:

- Catching the provider's 429: the case fails mid-plan, after partial work, and the quota is already gone for everything else.
- A counter in memory: it forgets on restart and is wrong with two workers.

A case stopped by the budget is blocked with the mode `budget`, not the model mode. The runner retries it once the window has room again, and starts nothing new while the budget is spent. Without that, a budget block would have looked like "no recording" and waited for a mode change that never comes. Replay mode, where every call is a recording, has no budget.

## Case memory

The planner sees what people decided on similar earlier cases, including a reviewer's reason for a rejection. Options:

1. **Embeddings of the case and its notes, nearest neighbours.** Each case costs an embedding call (quota). It matches on the wording a planner or reviewer happened to use. Neither choice nor result can be checked by hand.
2. **Structured similarity on fields the system already holds.** Trigger, lane (seller state to customer state), destination, category and risk score, each agreement weighted, with the reasons returned alongside the score.

Chosen: 2 (`driftline.agents.memory`, a pure module under the same architecture rule as the policy). It costs nothing and is deterministic. An interviewer or a reviewer can check every match by reading the `why_similar` list. A past case is shown only if it shares the trigger or the whole lane: a shared category and an identical risk score alone add up to the same score, and a test pins that they are not enough. Only decisions made before the case opened, in dataset time, are candidates. With a corpus of free-text notes worth searching, embeddings would earn their cost; the replay's cases do not have one.

## Drift and retraining

The drift study (`driftline.ml.drift`, development months only, so the holdout stays scored once) froze a model at the end of November 2017 and compared it with the same configuration retrained each month, under an alarm rule fixed before it ran. Its findings are reported as they came out:

- The rule alarmed in nearly every week, so it is uninformative on this data.
- Retraining lowered the Brier score in two of four months and raised it in the other two.

The console's live watch applies the same rule to the replay. It counts an order's outcome only once its promised day has ended. A first version counted "delivered, or the promise passed", which fills a recent window with early deliveries and showed the model over-predicting by a factor of thirty. The live watch is shown beside the study's verdict on the rule.

Monthly retraining is a scheduled workflow (`.github/workflows/retrain.yml`). It downloads the data, re-runs the release and the drift study, and opens a pull request if anything changed. Nothing reaches `main` without CI and review.

## Consequences

- A trace backend needs only an endpoint and a header, and the code does not change. Prompts never leave in a span.
- The console's cost figures are measured, and in replay mode they are honestly zero.
- The budget is enforced from the database, so it holds across restarts and workers, and a spent budget pauses cases instead of failing them.
- Case memory is explainable and free, and it misses similarity that only shows in the wording of notes.
