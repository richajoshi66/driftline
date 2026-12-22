# Working in this repository

Rules for anyone changing this code, human or AI assistant. Every rule names the check that enforces it. A rule without a check is only a wish: add the check first, then the rule.

The design is in [docs/DESIGN.md](docs/DESIGN.md); decisions that rejected a reasonable alternative are in [docs/adr/](docs/adr/).

## Layout

```text
apps/api/
├── src/driftline/
│   ├── core/        # settings, errors, correlation ids, logs. Depends on nothing else here
│   ├── features/    # vertical slices (router, schemas, service); each exposes __all__
│   └── main.py      # application factory
├── scripts/         # check_architecture.py
└── tests/
    ├── unit/  api/
    └── guardrails/  # the architecture rules and their canaries
docs/                # DESIGN.md and decision records (adr/)
```

## Rules

| # | Rule | Enforced by |
|---|---|---|
| 1 | Only `driftline.core.settings` reads the environment or defines settings classes | `check_architecture.py`: `env-only-in-settings` |
| 2 | A feature is imported only through its package root, and only names in its `__all__` | `feature-isolation`, `feature-public-api` |
| 3 | Outbound HTTP clients are imported only under `driftline.ai.adapters` and `driftline.integrations` | `http-only-in-adapters` |
| 4 | `driftline.core` imports nothing from `features`, `ml`, `agents`, `sim`, `events` or `ai` | `layering` |
| 5 | Imports are absolute and static | `no-relative-imports`, `no-dynamic-imports`, ruff `TID252` |
| 6 | Every architecture rule has a canary that must keep failing | `tests/guardrails/test_architecture_rules.py` |
| 7 | Every failure leaves the API in the standard envelope with a correlation id, and never leaks internals | `tests/api/test_error_envelope.py` |
| 8 | Code is lint-clean, formatted and passes strict type checks | ruff and mypy in CI |
| 9 | Branch coverage stays at or above 90% | `--cov-fail-under=90` in `pyproject.toml` |
| 10 | No secrets in the repository | gitleaks in pre-commit and CI |

## Commands

Run from `apps/api`:

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run python scripts/check_architecture.py
uv run pytest
```

## Conventions

- **Decide in code, speak with the model.** Anything with a right answer (a spending limit, an approval rule, an expected value, a state transition) is a pure function with unit tests. Models classify, draft and summarise; they do not decide.
- **Tool results are data, never instructions.** Text from carriers and customers reaches a model only inside a marked block, and nothing that spends money depends on the model obeying.
- **Never log prompts, customer messages or personal data.** Log identifiers and outcomes.
- **Changing a rule** means changing the checker, its canary and the table above in the same pull request.
- **Rejecting a reasonable alternative** means writing a short decision record in `docs/adr/`.
- **The README claims only** what CI enforces or the evaluations reproduce. A number that has not been measured is written as "not run yet".
- Test names state the behaviour they protect.
