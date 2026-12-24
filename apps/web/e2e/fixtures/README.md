# Recorded responses

These files are real responses from the API, recorded by `apps/api/scripts/record_console_fixtures.py` from a local replay 20.4 days into its window, on the Olist data. The journeys and the accessibility checks run against them with the API mocked (`e2e/mock-api.ts`), so they need no database and give the same result on every machine.

Derived from the _Brazilian E-Commerce Public Dataset by Olist_, CC BY-NC-SA 4.0.

To record them again, with the dev database seeded (`uv run python -m driftline.sim.world seed`), from `apps/api`:

```bash
uv run python scripts/record_console_fixtures.py ../web/e2e/fixtures
```

It empties the dev database's replay tables first.
