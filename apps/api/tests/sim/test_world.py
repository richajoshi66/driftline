from dataclasses import replace
from datetime import date

from driftline.sim import Window
from driftline.sim.world import prepare
from tests.ml.test_features import random_world

WINDOW = Window(date(2018, 2, 1), 56)


def test_orders_without_items_are_left_out_of_the_replay() -> None:
    raw = random_world(7, size=400)
    everyone = {row["order_id"] for row in prepare(raw, WINDOW)}
    emptied = sorted(everyone)[:5]

    raw = replace(raw, items=raw.items[~raw.items["order_id"].isin(emptied)])
    kept = {row["order_id"] for row in prepare(raw, WINDOW)}

    assert kept == everyone - set(emptied)
