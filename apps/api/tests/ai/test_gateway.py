from pathlib import Path

import pytest

from driftline.ai import (
    ConfigurationError,
    MissingRecordingError,
    ModelCatalog,
    ModelGateway,
    ModelSpec,
    StructuredRequest,
    StructuredResponse,
    Usage,
    build_gateway,
)
from driftline.ml.paths import repo_root

CATALOG = ModelCatalog.from_toml(
    """
[models."note.fast"]
provider = "fake"
model = "fake-lite"

[models."plan.strong"]
provider = "fake"
model = "fake-unpriced"

[prices."fake-lite"]
input = 0.30
output = 2.50
source = "https://example.invalid/prices"
as_of = "2026-12-21"
"""
)
REQUEST = StructuredRequest("Summarise.", ("facts",), {"type": "object"}, "v1")


class Fixed:
    async def generate(self, spec: ModelSpec, _request: StructuredRequest) -> StructuredResponse:
        return StructuredResponse(
            '{"ok": true}', Usage(1_000_000, 100_000, 300_000), spec.model, 5.0
        )


async def test_a_reply_carries_its_model_and_an_estimated_cost() -> None:
    gateway = ModelGateway(CATALOG, {"fake": Fixed()})

    reply = await gateway.generate("note.fast", REQUEST)

    assert reply.spec.model == "fake-lite"
    # 1M input at 0.30, plus (100k output + 300k thinking) at 2.50.
    assert reply.estimated_cost_usd == pytest.approx(0.30 + 0.4 * 2.50)


async def test_a_model_without_a_price_has_no_estimate() -> None:
    reply = await ModelGateway(CATALOG, {"fake": Fixed()}).generate("plan.strong", REQUEST)

    assert reply.estimated_cost_usd is None


async def test_an_unknown_name_or_provider_is_a_configuration_error() -> None:
    gateway = ModelGateway(CATALOG, {})

    with pytest.raises(ConfigurationError, match=r"known models: note\.fast, plan\.strong"):
        await gateway.generate("triage.fast", REQUEST)
    with pytest.raises(ConfigurationError, match="no adapter for provider 'fake'"):
        await gateway.generate("note.fast", REQUEST)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[models."a"]\nprovider = "gemini"', "missing 'model'"),
        ('[prices."m"]\ninput = 1\noutput = 2\nas_of = "x"', "missing 'source'"),
    ],
)
def test_an_incomplete_catalogue_is_refused(text: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        ModelCatalog.from_toml(text)


def test_the_project_catalogue_prices_every_model_it_names() -> None:
    catalog = ModelCatalog.from_file(repo_root() / "config" / "models.toml")

    for name in catalog.names():
        spec = catalog.resolve(name)
        assert spec.provider == "gemini"
        assert catalog.price(spec.model) is not None, spec.model


def test_calling_gemini_needs_a_key_and_replay_does_not(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="DRIFTLINE_GEMINI_API_KEY"):
        build_gateway(CATALOG, tmp_path, "live", None)

    assert build_gateway(CATALOG, tmp_path, "record", "a-key") is not None


async def test_replay_answers_only_from_recordings(tmp_path: Path) -> None:
    catalog = ModelCatalog.from_file(repo_root() / "config" / "models.toml")
    gateway = build_gateway(catalog, tmp_path, "replay", None)

    with pytest.raises(MissingRecordingError):
        await gateway.generate("note.fast", REQUEST)
