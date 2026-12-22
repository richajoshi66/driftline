"""The fast feature builder agrees with the slow as-of reference on every order."""

import random
from typing import cast

import pandas as pd
import pytest

from driftline.ml.asof import snapshot
from driftline.ml.data import RawTables, load_raw
from driftline.ml.features import (
    FEATURES,
    Events,
    build_features,
    categorical_names,
    feature_names,
)
from driftline.ml.labels import labels, population
from driftline.ml.paths import raw_dir
from driftline.ml.schema import MOMENTS, Moment
from tests.ml.reference_features import reference_features, same
from tests.ml.world import Order, build

T = pd.Timestamp
FMT = "%Y-%m-%d %H:%M:%S"


def random_world(seed: int, size: int = 90) -> RawTables:
    """Orders over four months, with several sellers and states, late and lost parcels."""
    rng = random.Random(seed)
    start = T("2018-01-01")
    orders = []
    for index in range(size):
        purchased = start + pd.Timedelta(minutes=rng.randrange(0, 60 * 24 * 110))
        promised = purchased.normalize() + pd.Timedelta(days=rng.randrange(3, 25))
        approved = purchased + pd.Timedelta(hours=rng.randrange(0, 60))
        handed = (
            None if rng.random() < 0.1 else approved + pd.Timedelta(hours=rng.randrange(1, 240))
        )
        if handed is not None and rng.random() < 0.03:
            handed = purchased - pd.Timedelta(hours=5)  # a recorded handover before purchase
        delivered = (
            None
            if handed is None or rng.random() < 0.1
            else handed + pd.Timedelta(hours=rng.randrange(-3, 24 * 25))
        )
        status = "delivered" if delivered else rng.choice(["shipped", "processing", "canceled"])
        extra = tuple(
            (rng.choice(["s1", "s2", "s3", "s4"]), float(rng.randrange(5, 300)))
            for _ in range(rng.choice([0, 0, 0, 1, 2]))
        )
        orders.append(
            Order(
                f"o{index:03d}",
                purchased.strftime(FMT),
                promised.strftime(FMT),
                approved=approved.strftime(FMT),
                handed=None if handed is None else handed.strftime(FMT),
                delivered=None if delivered is None else delivered.strftime(FMT),
                status=status,
                seller_id=rng.choice(["s1", "s2", "s3", "s4"]),
                price=float(rng.randrange(5, 300)),
                customer_state=rng.choice(["SP", "SP", "RJ", "BA"]),
                seller_state=rng.choice(["SP", "RJ"]),
                extra_items=extra,
            )
        )
    # Seller states must be consistent per seller: the first order's state wins.
    states: dict[str, str] = {}
    for order in orders:
        order.seller_state = states.setdefault(order.seller_id, order.seller_state)
    return build(orders)


def _compare(raw: RawTables, moment: Moment, order_ids: list[str]) -> list[str]:
    label_table = labels(raw.orders)
    fast = build_features(raw, label_table, moment, order_ids)
    problems = []
    for order_id in order_ids:
        at = cast(pd.Timestamp, fast["moment_time"][order_id])
        expected = reference_features(snapshot(raw, label_table, at), order_id, moment)
        for name in feature_names(moment):
            got = fast.loc[order_id, name]
            if not same(got, expected[name]):
                problems.append(
                    f"{moment} {order_id} {name}: fast {got!r}, reference {expected[name]!r}"
                )
    return problems


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("moment", MOMENTS)
def test_the_fast_builder_matches_the_as_of_reference_on_random_worlds(
    seed: int, moment: Moment
) -> None:
    raw = random_world(seed)
    scored = list(population(raw.orders, moment).order_ids)
    assert len(scored) > 40

    assert _compare(raw, moment, scored) == []


@pytest.mark.data
@pytest.mark.skipif(
    not (raw_dir() / "SOURCE.json").exists(), reason="the Olist data is not downloaded"
)
@pytest.mark.parametrize("moment", MOMENTS)
def test_the_fast_builder_matches_the_as_of_reference_on_the_real_data(moment: Moment) -> None:
    raw = load_raw(raw_dir())
    scored = list(population(raw.orders, moment).order_ids)
    sample = random.Random(7).sample(scored, 40)

    assert _compare(raw, moment, sample) == []


def test_a_rate_with_no_known_outcome_is_the_prior_and_a_mean_with_no_event_is_missing() -> None:
    raw = build([Order("only", "2018-01-02 09:00:00", "2018-01-20", handed="2018-01-03 09:00:00")])
    features = build_features(raw, labels(raw.orders), "ordered", ["only"])

    assert features.loc["only", "seller_late_rate_90d"] == pytest.approx(0.08)
    assert pd.isna(features.loc["only", "global_late_rate_14d"])
    assert pd.isna(features.loc["only", "global_handover_hours_7d"])


def test_events_count_and_sum_inside_a_half_open_window() -> None:
    import numpy as np

    events = Events(
        np.array([0, 0, 0, 1]), np.array([10, 20, 30, 20]), np.array([1.0, 2.0, 4.0, 8.0])
    )

    count, total = events.window(np.array([0, 0, 1]), np.array([30, 20, 25]), 10)

    assert list(count) == [1, 1, 1]  # (20, 30] holds 30; (10, 20] holds 20; group 1 holds 20
    assert list(total) == [4.0, 2.0, 8.0]


def test_the_feature_lists_differ_only_by_the_handover_features() -> None:
    ordered, handed = set(feature_names("ordered")), set(feature_names("handed_to_carrier"))

    assert handed - ordered == {f.name for f in FEATURES if f.handover_only}
    assert categorical_names("ordered") == [
        "category",
        "payment_type",
        "customer_state",
        "seller_state",
    ]
