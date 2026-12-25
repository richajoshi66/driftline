"""The daily model-call budget: the free tier's quota, enforced before the call.

The free Gemini tier allows a fixed number of requests a day. Running out at the
provider means a 429 in the middle of a case. So the agent counts what it has
spent, from its own ledger, and stops *before* the call that would go over:

- Only calls a provider answered count. A call answered from a recording costs
  nothing and is not counted (``case_steps.replayed``).
- The window is the last 24 hours of wall time, not dataset time: the quota is
  the provider's, and the provider's clock is the real one.
- A spent budget raises ``BudgetExhaustedError``. The planner's step turns that
  into a block marked ``budget``, and the runner retries those cases once the
  window has room again, rather than leaving them blocked for good.

The limit sits below the provider's own quota (``DRIFTLINE_MODEL_CALLS_PER_DAY``,
150 against about 200), leaving room for the evals and for a person trying it.
"""

from collections.abc import Awaitable, Callable

from driftline.agents.ports import Models
from driftline.ai import BudgetExhaustedError, Reply, StructuredRequest

Spent = Callable[[], Awaitable[int]]
"""How many provider-answered model calls the last 24 hours hold."""


class BudgetedModels:
    """The model gateway behind a daily limit on provider-answered calls."""

    def __init__(self, models: Models, limit: int, spent: Spent) -> None:
        self._models = models
        self._limit = limit
        self._spent = spent

    async def remaining(self) -> int:
        return max(0, self._limit - await self._spent())

    async def generate(self, logical_name: str, request: StructuredRequest) -> Reply:
        if await self.remaining() <= 0:
            raise BudgetExhaustedError(
                f"the daily budget of {self._limit} model calls is spent; "
                "the case resumes when the 24-hour window has room"
            )
        return await self._models.generate(logical_name, request)
