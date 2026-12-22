"""The as-of view shows what was known at an instant, and nothing from later."""

from dataclasses import replace

import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from driftline.ml.asof import LeakageError, assert_known_at, snapshot
from driftline.ml.data import RawTables
from driftline.ml.labels import labels, moment_time, population
from driftline.ml.schema import MOMENTS, forbidden_columns
from tests.ml.world import Order, build

T = pd.Timestamp


@pytest.fixture
def raw() -> RawTables:
    return build(
        [
            Order(
                "past",
                "2018-01-02 09:00:00",
                "2018-01-20",
                approved="2018-01-02 10:00:00",
                handed="2018-01-04 10:00:00",
                delivered="2018-01-25 10:00:00",
            ),
            Order(
                "current",
                "2018-01-15 09:00:00",
                "2018-02-05",
                approved="2018-01-15 12:00:00",
                handed="2018-01-18 10:00:00",
                delivered="2018-01-30 10:00:00",
            ),
            Order("future", "2018-02-01 09:00:00", "2018-02-20", delivered="2018-02-10 10:00:00"),
        ]
    )


def _view(raw: RawTables, at: str) -> pd.DataFrame:
    return snapshot(raw, labels(raw.orders), T(at)).orders.set_index("order_id")


def test_orders_placed_after_the_instant_do_not_exist_yet(raw: RawTables) -> None:
    view = snapshot(raw, labels(raw.orders), T("2018-01-16"))

    assert list(view.orders["order_id"]) == ["past", "current"]
    assert set(view.items["order_id"]) == {"past", "current"}
    assert set(view.payments["order_id"]) == {"past", "current"}


def test_events_are_masked_until_they_happen(raw: RawTables) -> None:
    before = _view(raw, "2018-01-15 11:00:00").loc["current"]
    after = _view(raw, "2018-01-31").loc["current"]

    assert pd.isna(before["order_approved_at"])
    assert pd.isna(before["order_delivered_carrier_date"])
    assert pd.isna(before["order_delivered_customer_date"])
    assert after["order_delivered_customer_date"] == T("2018-01-30 10:00:00")
    # The promise is known from purchase.
    assert before["order_estimated_delivery_date"] == T("2018-02-05")


def test_an_outcome_is_visible_only_after_the_promised_day_has_ended(raw: RawTables) -> None:
    # "past" was promised for 20 January and was still on its way at the end of that day.
    assert pd.isna(_view(raw, "2018-01-20 23:00:00").loc["past", "late"])
    assert _view(raw, "2018-01-21 00:00:00").loc["past", "late"]


def test_an_on_time_delivery_does_not_reveal_its_outcome_early(raw: RawTables) -> None:
    # "current" arrived on 30 January, before its 5 February promise, but its outcome
    # counts only from 6 February, like a late order's would.
    view = _view(raw, "2018-02-01")

    assert view.loc["current", "order_delivered_customer_date"] == T("2018-01-30 10:00:00")
    assert pd.isna(view.loc["current", "late"])
    assert not _view(raw, "2018-02-06").loc["current", "late"]


def test_a_canceled_order_never_contributes_an_outcome() -> None:
    raw = build([Order("gone", "2018-01-02 09:00:00", "2018-01-20", status="canceled")])

    assert pd.isna(_view(raw, "2018-06-01").loc["gone", "late"])


def test_forbidden_columns_are_absent_not_masked(raw: RawTables) -> None:
    view = snapshot(raw, labels(raw.orders), T("2019-01-01"))

    assert "order_status" not in view.orders.columns
    assert not forbidden_columns() & set(view.orders.columns)


def test_a_view_with_a_value_from_the_future_is_caught(raw: RawTables) -> None:
    view = snapshot(raw, labels(raw.orders), T("2018-01-16"))
    tampered = view.orders.copy()
    tampered.loc[1, "order_delivered_customer_date"] = T("2018-01-30 10:00:00")

    with pytest.raises(LeakageError, match="shown before it was known"):
        assert_known_at(replace(view, orders=tampered))


def test_items_of_an_order_not_yet_placed_are_caught(raw: RawTables) -> None:
    view = snapshot(raw, labels(raw.orders), T("2018-01-16"))

    with pytest.raises(LeakageError, match="not yet placed"):
        assert_known_at(replace(view, items=raw.items))


def test_a_promise_in_the_future_is_legitimate_because_it_is_known_from_purchase(
    raw: RawTables,
) -> None:
    view = snapshot(raw, labels(raw.orders), T("2018-01-16"))

    assert view.orders["order_estimated_delivery_date"].max() > view.at
    assert_known_at(view)


def test_a_view_with_a_forbidden_column_is_caught(raw: RawTables) -> None:
    view = snapshot(raw, labels(raw.orders), T("2018-01-16"))

    with pytest.raises(LeakageError, match="order_status"):
        assert_known_at(replace(view, orders=view.orders.assign(order_status="delivered")))


# Random worlds -----------------------------------------------------------------------------

START = T("2018-01-01")


@st.composite
def orders(draw: st.DrawFn, index: int) -> Order:
    purchased = START + pd.Timedelta(minutes=draw(st.integers(0, 60 * 24 * 40)))
    promised = purchased.normalize() + pd.Timedelta(days=draw(st.integers(2, 30)))
    approved = purchased + pd.Timedelta(hours=draw(st.integers(0, 72)))
    handed = (
        None
        if draw(st.booleans()) and draw(st.booleans())
        else approved + pd.Timedelta(hours=draw(st.integers(1, 24 * 12)))
    )
    delivered = (
        None
        if handed is None or not draw(st.integers(0, 9))
        else handed + pd.Timedelta(hours=draw(st.integers(1, 24 * 30)))
    )
    status = (
        "delivered" if delivered is not None else draw(st.sampled_from(["shipped", "processing"]))
    )
    fmt = "%Y-%m-%d %H:%M:%S"
    return Order(
        f"o{index}",
        purchased.strftime(fmt),
        promised.strftime(fmt),
        approved=approved.strftime(fmt),
        handed=None if handed is None else handed.strftime(fmt),
        delivered=None if delivered is None else delivered.strftime(fmt),
        status=status,
        seller_id=draw(st.sampled_from(["s1", "s2"])),
    )


@st.composite
def worlds(draw: st.DrawFn) -> RawTables:
    count = draw(st.integers(1, 12))
    return build([draw(orders(index)) for index in range(count)])


instants = st.integers(-2, 80).map(lambda days: START + pd.Timedelta(hours=days * 24 + 7))


@settings(max_examples=60, deadline=None)
@given(raw=worlds(), at=instants)
def test_no_snapshot_ever_shows_anything_from_after_its_instant(
    raw: RawTables, at: pd.Timestamp
) -> None:
    label_table = labels(raw.orders)
    view = snapshot(raw, label_table, at)

    assert_known_at(view)
    expected = raw.orders.loc[raw.orders["order_purchase_timestamp"] <= at, "order_id"]
    assert list(view.orders["order_id"]) == list(expected)
    visible = label_table.loc[view.orders["order_id"]]
    known = (visible["label_known_at"] <= at) & visible["labelled"]
    assert list(view.orders["late"].notna()) == list(known)


@settings(max_examples=60, deadline=None)
@given(raw=worlds())
def test_at_its_own_scoring_moment_an_order_never_sees_its_own_outcome(raw: RawTables) -> None:
    label_table = labels(raw.orders)
    for moment in MOMENTS:
        scored = population(raw.orders, moment).order_ids
        times = moment_time(raw.orders, moment).set_axis(raw.orders["order_id"])
        for order_id in scored:
            view = snapshot(raw, label_table, times[order_id]).orders.set_index("order_id")
            own = view.loc[order_id]
            assert pd.isna(own["late"]), (moment, order_id)
            assert pd.isna(own["order_delivered_customer_date"]), (moment, order_id)
