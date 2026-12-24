"""The graph's typed state, checkpointed to PostgreSQL after every step.

Everything here must be plain data (it is serialised into the checkpoint). The
four investigation branches run in parallel and each writes its own key of
``facts``, so ``facts`` merges dictionaries and ``flags`` concatenates lists:
those reducers are what lets parallel writes meet without overwriting each other.
"""

import operator
from typing import Annotated, Any, TypedDict


def merge(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    return {**left, **right}


class CaseState(TypedDict, total=False):
    case_id: str
    case: dict[str, Any]
    """What the case is about, as plain facts for the prompts (no ids, no wall times)."""
    facts: Annotated[dict[str, Any], merge]
    flags: Annotated[list[str], operator.add]
    assessment: str
    options: list[dict[str, Any]]
    """The planner's options with the policy check's verdict on each."""
    recommended: int
    decision_id: int
    """The ``decisions`` row a person (or the timeout) wrote; the graph reads it on resume."""
    decision_action: str
    executed: list[dict[str, Any]]
    """Each action's kind, idempotency key and status, as the execute node left it."""
    outcome: str
    """The state the graph last moved the case to."""
    note: str
