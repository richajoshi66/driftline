"""Record the console's end-to-end fixtures from the real API.

Runs the replay on the dev database 20.4 days into its window, then saves the
responses the console reads. It empties the replay tables first, so run it only
against the dev database (``scripts/dev_db.py``) with the window seeded::

    uv run python scripts/record_console_fixtures.py ../web/e2e/fixtures
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from driftline.core.settings import Settings
from driftline.events import Outbox, RiskScore, Shipment
from driftline.features.models import load_registry
from driftline.main import create_app
from driftline.ml.artefact import Artefact
from driftline.sim import tick
from driftline.sim.tables import SimClock

DEV_URL = "postgresql+asyncpg://driftline@127.0.0.1:54331/driftline"
DAYS = 20.4

RESPONSES = {
    "shipments.json": "/api/v1/shipments?limit=50",
    "shipments-risk.json": "/api/v1/shipments?limit=50&min_risk=0.3",
    "clock.json": "/api/v1/clock",
}
MODELS = {"model-ordered.json": "ordered", "model-handed.json": "handed_to_carrier"}


async def _run(settings: Settings) -> None:
    registry = load_registry()

    def lookup(moment: str, at: datetime) -> Artefact:
        return registry.in_service(moment, at).artefact

    engine = create_async_engine(DEV_URL)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for table in (Outbox, RiskScore, Shipment, SimClock):
            await session.execute(delete(table))
        await session.commit()
        started = datetime.now(UTC) - timedelta(seconds=DAYS * 86_400 / settings.sim_speed)
        uncapped = settings.model_copy(update={"sim_max_events_per_tick": 10**6})
        await tick(session, uncapped, lookup, started)
        await tick(session, uncapped, lookup, datetime.now(UTC))
    await engine.dispose()


def _save(path: Path, body: object) -> None:
    text = json.dumps(body, indent=1, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    # Visits must not move the world while it is being recorded.
    settings = Settings(_env_file=None, database_url=DEV_URL, sim_visit_tick_seconds=3600.0)
    asyncio.run(_run(settings))
    with TestClient(create_app(settings)) as client:
        for name, path in RESPONSES.items():
            response = client.get(path)
            response.raise_for_status()
            _save(args.out / name, response.json())
        # The console asks for the model in service in the dataset month, as here.
        month = json.loads((args.out / "clock.json").read_text("utf-8"))["dataset_time"][:7]
        for name, moment in MODELS.items():
            response = client.get(
                "/api/v1/models/current", params={"moment": moment, "at": f"{month}-01T00:00:00"}
            )
            response.raise_for_status()
            _save(args.out / name, response.json())
        cursor = json.loads((args.out / "shipments.json").read_text("utf-8"))["next_cursor"]
        response = client.get(f"/api/v1/shipments?limit=50&cursor={cursor}")
        response.raise_for_status()
        _save(args.out / "shipments-2.json", response.json())
    print(f"recorded {len(RESPONSES) + len(MODELS) + 1} responses in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
