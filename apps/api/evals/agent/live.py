"""The real models for a suite run: the gateway, as the application builds it.

Record mode calls Gemini once per new request and saves the reply under
``evals/agent/cassettes``; replay mode answers from those recordings and needs
no key. A missing recording blocks the scenario, which the results report as
blocked, never as a pass or a fail.
"""

from pathlib import Path

from driftline.agents.runner import config_dir
from driftline.ai import Mode, ModelCatalog, ModelGateway, build_gateway
from driftline.core.settings import Settings

CASSETTES = Path(__file__).resolve().parent / "cassettes"


def gateway(mode: str) -> ModelGateway:
    settings = Settings()
    catalog = ModelCatalog.from_file(config_dir(settings) / "models.toml")
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    chosen: Mode = "record" if mode == "record" else "live" if mode == "live" else "replay"
    return build_gateway(catalog, CASSETTES, chosen, key)
