"""The daily model-call budget stops before the call that would go over."""

import pytest

from driftline.agents.budget import BudgetedModels
from driftline.agents.prompts import NOTE_VERSION
from driftline.ai import BudgetExhaustedError, StructuredRequest
from tests.agents.fakes import ScriptedModels

REQUEST = StructuredRequest("i", ("p",), {"type": "object"}, NOTE_VERSION)


def _counter(start: int) -> tuple[list[int], BudgetedModels, ScriptedModels]:
    spent = [start]

    async def count() -> int:
        return spent[0]

    models = ScriptedModels()
    return spent, BudgetedModels(models, 3, count), models


async def test_calls_go_through_while_the_window_has_room() -> None:
    _, budget, models = _counter(2)
    assert await budget.remaining() == 1
    reply = await budget.generate("note.fast", REQUEST)
    assert reply.prompt_version == NOTE_VERSION
    assert len(models.requests) == 1


async def test_a_spent_budget_refuses_before_calling_the_provider() -> None:
    spent, budget, models = _counter(3)
    with pytest.raises(BudgetExhaustedError, match="daily budget of 3"):
        await budget.generate("note.fast", REQUEST)
    assert models.requests == []  # the provider never saw it
    spent[0] = 7  # over, e.g. after the limit was lowered: never negative
    assert await budget.remaining() == 0
