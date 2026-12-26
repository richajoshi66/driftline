"""Build the replay's script from the Olist data, and load it.

From ``apps/api``, with the data downloaded and ``DRIFTLINE_DATABASE_URL`` set::

    uv run python -m driftline.sim.world seed

Every order purchased inside the replay window is included, whatever happened
to it later. A live system cannot know at checkout that an order will be
cancelled, so the replay does not know either. That differs from the evaluation
populations, which leave out orders without a gradable outcome.

The one exception: orders with no item rows. Olist exports 775 of them and none
was ever delivered (767 ended unavailable or cancelled). At checkout a live order
always has its items, so "no items" is the export recording the order's fate,
not something a live system could see. Scored, every item feature is missing and
the model extrapolates to near certainty (0.998 on the real window, which has
25 such orders). They are left out. The evaluation never scored them: the
holdout window has none in either scored population.

Features are precomputed for each order at each moment it reaches, with the
verified as-of builder (``driftline.ml.features.build_features``). They are what
was known at that moment and nothing later, because that builder is tested
against the as-of reference view. Decision record 4 explains why they are
precomputed rather than rebuilt from the event log.
"""

import argparse
import asyncio
import math
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from driftline.core.settings import Settings
from driftline.events.tables import Outbox, RiskScore, Shipment
from driftline.ml import paths
from driftline.ml.asof import timeline
from driftline.ml.data import RawTables, load_raw
from driftline.ml.features import MISSING, build_features
from driftline.ml.labels import labels
from driftline.sim.clock import Window
from driftline.sim.tables import ReplayOrder, SimClock


def _plain(value: Any) -> Any:
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return value


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    features = frame.drop(columns=["moment_time"])
    return [{str(k): _plain(v) for k, v in row.items()} for _, row in features.iterrows()]


def _when(value: Any) -> Any:
    return None if pd.isna(value) else pd.Timestamp(value).to_pydatetime()


def prepare(raw: RawTables, window: Window) -> list[dict[str, Any]]:
    """One row per order with items purchased in the window, ready for ``replay_orders``."""
    label_table = labels(raw.orders)
    tl = timeline(raw, label_table)
    inside = (tl["purchased_at"] >= window.begins) & (tl["purchased_at"] < window.ends)
    inside &= tl.index.isin(raw.items["order_id"])
    tl = tl[inside]
    ids = tl.index
    ordered = build_features(raw, label_table, "ordered", ids)
    valid_handover = tl["handed_at"].notna() & (tl["handed_at"] >= tl["purchased_at"])
    promised_end = tl["promised"] + pd.Timedelta(days=1)
    before_promise = tl["handed_at"] < promised_end
    handed_ids = ids[(valid_handover & before_promise).to_numpy()]
    handed = build_features(raw, label_table, "handed_to_carrier", handed_ids)
    ordered_records = dict(zip(ordered.index, _records(ordered), strict=True))
    handed_records = dict(zip(handed.index, _records(handed), strict=True))
    valid = valid_handover.to_dict()
    ends = promised_end.to_dict()
    rows = []
    for order_id, t in tl.iterrows():
        f = ordered_records[order_id]
        rows.append(
            {
                "order_id": str(order_id),
                "purchased_at": _when(t["purchased_at"]),
                "approved_at": _when(t["approved_at"]),
                "handed_at": _when(t["handed_at"]) if valid[order_id] else None,
                "delivered_at": _when(t["delivered_at"]),
                "promised_end": _when(ends[order_id]),
                "customer_state": str(f["customer_state"] or MISSING),
                "seller_state": str(f["seller_state"] or MISSING),
                "category": str(f["category"] or MISSING),
                "total_price": f["total_price"],
                "features_ordered": f,
                "features_handed": handed_records.get(order_id),
            }
        )
    return rows


async def load(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Replace the script and restart the clock: the next tick begins a new world."""
    await session.execute(delete(SimClock))
    await session.execute(delete(ReplayOrder))
    for start in range(0, len(rows), 2000):
        await session.execute(insert(ReplayOrder), rows[start : start + 2000])
    await session.commit()


async def restart(session: AsyncSession) -> None:
    """Empty the replayed world and stop the clock: the next tick starts epoch 1 afresh.

    The script stays. Cases, events and scores go with their shipments.
    """
    for table in (Outbox, RiskScore, Shipment, SimClock):
        await session.execute(delete(table))
    await session.commit()


async def _restart(url: str) -> None:
    engine = create_async_engine(url)
    async with async_sessionmaker(engine)() as session:
        await restart(session)
    await engine.dispose()


async def _seed(url: str, rows: list[dict[str, Any]]) -> None:
    engine = create_async_engine(url)
    async with async_sessionmaker(engine)() as session:
        await load(session, rows)
    await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the replay window into the database")
    parser.add_argument("command", choices=["seed", "restart"])
    parser.add_argument("--data", type=Path, default=None)
    args = parser.parse_args(argv)
    settings = Settings()
    if settings.database_url is None:
        print("DRIFTLINE_DATABASE_URL is not set")
        return 2
    if args.command == "restart":
        asyncio.run(_restart(settings.database_url.get_secret_value()))
        print("emptied the replayed world: the next tick starts a new epoch 1")
        return 0
    window = Window(settings.sim_window_start, settings.sim_window_days)
    rows = prepare(load_raw(args.data or paths.raw_dir()), window)
    asyncio.run(_seed(settings.database_url.get_secret_value(), rows))
    print(f"loaded {len(rows)} orders from {window.begins:%Y-%m-%d} to {window.ends:%Y-%m-%d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
