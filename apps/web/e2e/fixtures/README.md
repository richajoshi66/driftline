# Recorded responses

These files are real responses from the API, recorded by `apps/api/scripts/record_console_fixtures.py` from a local replay 20.4 days into its window, on the Olist data. The journeys and the accessibility checks run against them with the API mocked (`e2e/mock-api.ts`), so they need no database and give the same result on every machine.

The case files (`cases-*.json`, `case-*.json`) come from the same run. The recorder runs the agent on four cases and then decides three of them, approving one, editing one and rejecting one, through the real decision endpoint. **No model run has been recorded yet, so the planner in that run is scripted**: the options and their rationales are the recorder's text, each marked "Scripted", and the timeline names the model `scripted-planner`. The investigation, the policy check, the decisions, the actions and their effects are the real system's. In replay mode the note model has no recording either, so the closing notes are the ones code writes.

After the decisions the recorder saves the case metrics (`case-metrics.json`), the committed evaluation as the API serves it (`model-report-*.json`) and the live drift watch at that instant (`model-drift-*.json`). The scripted planner's answers are marked as answered without a provider, like a recording, so they count against no budget and the metrics show no provider calls and no cost. Every step carries the trace id it ran under in the recording run.

Derived from the _Brazilian E-Commerce Public Dataset by Olist_, CC BY-NC-SA 4.0.

To record them again, with the dev database seeded (`uv run python -m driftline.sim.world seed`), from `apps/api`:

```bash
uv run python scripts/record_console_fixtures.py ../web/e2e/fixtures
```

It empties the dev database's replay tables first.
