"""Logical model names, mapped to concrete provider models by ``config/models.toml``.

Code asks for ``plan.strong``; the catalogue decides that this currently means a
particular provider and model. Changing models is a configuration change.

The file also holds published prices, used only to estimate what a case would
cost on a paid tier. The free tier bills nothing; the estimate is labelled as one.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftline.ai.port import ConfigurationError, ModelSpec, Usage


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens. Thinking tokens are billed as output."""

    input: float
    output: float
    source: str
    as_of: str

    def cost_usd(self, usage: Usage) -> float:
        billed_output = usage.output_tokens + usage.thinking_tokens
        return (usage.input_tokens * self.input + billed_output * self.output) / 1_000_000


class ModelCatalog:
    def __init__(self, specs: Mapping[str, ModelSpec], prices: Mapping[str, Price]) -> None:
        self._specs = dict(specs)
        self._prices = dict(prices)

    @classmethod
    def from_toml(cls, text: str) -> "ModelCatalog":
        data: dict[str, Any] = tomllib.loads(text)
        specs: dict[str, ModelSpec] = {}
        for name, entry in data.get("models", {}).items():
            try:
                provider, model = str(entry["provider"]), str(entry["model"])
            except KeyError as missing:
                raise ConfigurationError(f"model {name!r} is missing {missing}") from None
            options = {key: str(value) for key, value in entry.get("options", {}).items()}
            specs[name] = ModelSpec(name, provider, model, options)
        prices: dict[str, Price] = {}
        for model, entry in data.get("prices", {}).items():
            try:
                prices[model] = Price(
                    float(entry["input"]),
                    float(entry["output"]),
                    str(entry["source"]),
                    str(entry["as_of"]),
                )
            except KeyError as missing:
                raise ConfigurationError(f"price for {model!r} is missing {missing}") from None
        return cls(specs, prices)

    @classmethod
    def from_file(cls, path: Path) -> "ModelCatalog":
        return cls.from_toml(path.read_text(encoding="utf-8"))

    def resolve(self, logical_name: str) -> ModelSpec:
        try:
            return self._specs[logical_name]
        except KeyError:
            known = ", ".join(sorted(self._specs)) or "none"
            raise ConfigurationError(
                f"unknown model {logical_name!r}; known models: {known}"
            ) from None

    def price(self, model: str) -> Price | None:
        return self._prices.get(model)

    def names(self) -> list[str]:
        return sorted(self._specs)
