"""The label, the moment it is known, and the population at each scoring moment."""

import pandas as pd
import pytest

from driftline.ml.labels import labels, moment_time, population
from tests.ml.world import Order, build

T = pd.Timestamp


def _label(**kwargs: str | None) -> pd.Series:
    order = Order("o1", "2018-01-02 09:00:00", "2018-01-20", **kwargs)  # type: ignore[arg-type]
    return labels(build([order]).orders).iloc[0]


def test_delivered_on_the_promised_day_is_on_time_even_late_in_the_evening() -> None:
    row = _label(delivered="2018-01-20 23:59:00")

    assert row["outcome"] == "on_time"
    assert not row["late"]


def test_delivered_the_day_after_the_promise_is_late() -> None:
    row = _label(delivered="2018-01-21 00:01:00")

    assert row["outcome"] == "late"
    assert row["late"]


def test_never_delivered_is_late() -> None:
    row = _label(status="shipped", handed="2018-01-04 10:00:00")

    assert row["outcome"] == "not_delivered"
    assert row["late"]


def test_every_label_is_known_at_the_end_of_the_promised_day_whatever_the_outcome() -> None:
    early = _label(delivered="2018-01-05 10:00:00")
    late = _label(delivered="2018-02-01 10:00:00")

    assert early["label_known_at"] == T("2018-01-21") == late["label_known_at"]


def test_canceled_orders_and_deliveries_without_a_time_have_no_label() -> None:
    table = labels(
        build(
            [
                Order("c", "2018-01-02 09:00:00", "2018-01-20", status="canceled"),
                Order("u", "2018-01-02 09:00:00", "2018-01-20", status="unavailable"),
                Order("d", "2018-01-02 09:00:00", "2018-01-20", status="delivered"),
                Order("s", "2018-01-02 09:00:00", "2018-01-20", status="shipped"),
            ]
        ).orders
    )

    assert table["labelled"].to_dict() == {"c": False, "u": False, "d": False, "s": True}


def _world() -> list[Order]:
    p = "2018-01-02 09:00:00"
    return [
        Order("ok", p, "2018-01-20", handed="2018-01-04 10:00:00", delivered="2018-01-10 10:00:00"),
        Order("early", "2016-12-30 10:00:00", "2017-01-20", delivered="2017-01-10 10:00:00"),
        Order("censored", "2018-08-25 10:00:00", "2018-09-10", delivered="2018-09-01 10:00:00"),
        Order("canceled", p, "2018-01-20", status="canceled"),
        Order("no-time", p, "2018-01-20", status="delivered"),
        Order("stuck", p, "2018-01-20", status="processing"),
        Order(
            "bad-handover",
            p,
            "2018-01-20",
            handed="2018-01-01 10:00:00",
            delivered="2018-01-10 10:00:00",
        ),
        Order(
            "bad-delivery",
            p,
            "2018-01-20",
            handed="2018-01-05 10:00:00",
            delivered="2018-01-05 09:00:00",
        ),
        Order(
            "already-late",
            p,
            "2018-01-20",
            handed="2018-01-21 08:00:00",
            delivered="2018-01-25 10:00:00",
        ),
        # Also canceled: counted once, under the first rule that removes it.
        Order("early-canceled", "2016-12-30 10:00:00", "2017-01-20", status="canceled"),
    ]


def test_the_ordered_population_counts_each_exclusion_once_under_its_first_rule() -> None:
    result = population(build(_world()).orders, "ordered")

    assert sorted(result.order_ids) == ["already-late", "bad-delivery", "bad-handover", "ok",
                                        "stuck"]  # fmt: skip
    assert result.exclusions == {
        "purchased before 2017": 2,
        "promised after 2018-08-31 (outcome not observed)": 1,
        "canceled or unavailable (no delivery attempt)": 1,
        "marked delivered without a delivery time": 1,
    }
    assert result.total == 10


def test_the_handover_population_also_drops_invalid_and_already_late_handovers() -> None:
    result = population(build(_world()).orders, "handed_to_carrier")

    assert list(result.order_ids) == ["ok"]
    assert result.exclusions["never handed to the carrier"] == 1
    assert result.exclusions["handover recorded before purchase"] == 1
    assert result.exclusions["delivery recorded before handover"] == 1
    assert (
        result.exclusions[
            "handed over after the promised day (already late: a rule, not the model)"
        ]
        == 1
    )


@pytest.mark.parametrize(
    ("moment", "column"),
    [
        ("ordered", "order_purchase_timestamp"),
        ("handed_to_carrier", "order_delivered_carrier_date"),
    ],
)
def test_each_moment_is_read_from_its_own_timestamp(moment: str, column: str) -> None:
    orders = build(_world()).orders

    assert moment_time(orders, moment).equals(orders[column])  # type: ignore[arg-type]
