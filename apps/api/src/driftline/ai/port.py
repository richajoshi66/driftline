"""The model port: what the rest of the code may ask a language model to do.

The agents depend on these types only. Provider details (URLs, request shapes,
retry headers) stay in ``driftline.ai.adapters``, which only ``driftline.ai``
imports (architecture rule ``models-through-gateway``).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ModelSpec:
    """A concrete model, resolved from a logical name by the catalogue."""

    logical_name: str
    provider: str
    model: str
    options: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StructuredRequest:
    """Ask for one JSON object that conforms to ``json_schema``.

    ``parts`` are text blocks. Anything that came from outside the system (a
    carrier's note, a customer's message) is wrapped by the caller in a marked
    data block before it gets here: the model is told it is data, never
    instructions, and nothing that spends money depends on it obeying.
    """

    instructions: str
    parts: Sequence[str]
    json_schema: Mapping[str, Any]
    prompt_version: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    thinking_tokens: int = 0


@dataclass(frozen=True)
class StructuredResponse:
    text: str
    usage: Usage
    provider_model: str
    latency_ms: float
    attempts: int = 1
    replayed: bool = False
    """True when a recording answered: no call was made and nothing was spent."""


class StructuredModel(Protocol):
    """Anything that can turn a request into a schema-conforming JSON reply."""

    async def generate(self, spec: ModelSpec, request: StructuredRequest) -> StructuredResponse:
        """Return the model's reply, or raise a ``ModelError``."""
        ...


class ModelError(Exception):
    """A model call failed. Subclasses say how."""


class RateLimitedError(ModelError):
    """The provider refused for quota or rate reasons and a retry within budget is not possible."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class ModelUnavailableError(ModelError):
    """The provider failed or timed out after every allowed attempt."""


class InvalidResponseError(ModelError):
    """The provider answered, but not with a usable reply."""


class ConfigurationError(ModelError):
    """The model cannot be called as configured, for example a missing key or unknown name."""


class MissingRecordingError(ModelError):
    """Replay mode found no recording for a request."""


class BudgetExhaustedError(ModelError):
    """The service's daily allowance of model calls is spent; replays still work."""
