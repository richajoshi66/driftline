# 1. Enforce architecture rules in code, with canaries

Date: 2026-12-22. Status: accepted.

## Context

Driftline mixes four kinds of code that fail in different ways: an HTTP API, a model-training pipeline, an agent graph that spends (simulated) money, and a replay simulator. The boundaries between them are what keep it testable: configuration read in one place, outbound HTTP in one place, features that do not reach into each other, a core that depends on nothing. Boundaries written only in a README erode as soon as a deadline arrives.

## Options considered

1. **A README section.** Free, and ignored under pressure.
2. **`import-linter`.** Declarative contracts for import layering. It does not cover reading the environment, dynamic imports or names outside a feature's `__all__`, so a second tool would be needed anyway.
3. **A small `ast` checker in the repository, with canaries.** About 250 lines. Each rule is a function; each rule has a file of deliberately bad code that must keep failing, so a rule that is weakened or deleted turns CI red.

## Decision

Option 3, carried over from an earlier project where it proved itself. `apps/api/scripts/check_architecture.py` runs in pre-commit and CI; `tests/guardrails/` holds the canaries and fails if any rule has none.

## Consequences

- New rules are cheap to add. Later milestones add project-specific ones (leakage columns kept out of feature code, a policy module that cannot import a model client) with a canary each.
- The checker reads source, not runtime behaviour: `getattr(os, "environ")` would pass. The `no-dynamic-imports` rule and code review cover the obvious escape hatches; the rest is accepted.
