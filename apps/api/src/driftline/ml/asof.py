"""The world as it was known at one instant: the only view feature code receives.

``snapshot(raw, label_table, at)`` is the reference definition of "known at
``at``". It is deliberately simple, so that it is obviously correct:

1. Orders purchased after ``at`` do not exist yet. Their items and payments go too.
2. Every ``event`` column is masked (set to missing) on rows where the moment it
   becomes known (its ``known_from`` column) is later than ``at``. A delivery
   time, for example, appears only once the delivery has happened.
3. ``forbidden`` columns are dropped. They are not masked; they are absent.
4. The outcome of an order (``late``) is visible only after the end of its
   promised day, when it is known for certain (see ``labels.py``), and only for
   orders that have a label at all (not canceled).

It is too slow to build one snapshot per order for training (100,000 orders).
The fast feature builders compute the same thing with sorted, cumulative
joins, and a test checks them against this reference on sampled instants.
"""

from dataclasses import dataclass

import pandas as pd

from driftline.ml.data import RawTables
from driftline.ml.schema import (
    APPROVED,
    DELIVERED,
    HANDED_TO_CARRIER,
    PROMISED,
    PURCHASED,
    TABLES_BY_NAME,
    Table,
)


class LeakageError(AssertionError):
    """A value from after the snapshot instant, or a forbidden column, reached feature code."""


@dataclass(frozen=True)
class Snapshot:
    at: pd.Timestamp
    orders: pd.DataFrame
    """Visible orders, masked. Includes ``late``: missing until the outcome is known."""
    items: pd.DataFrame
    payments: pd.DataFrame
    customers: pd.DataFrame
    sellers: pd.DataFrame
    products: pd.DataFrame
    categories: pd.DataFrame
    geolocation: pd.DataFrame


def _visible(frame: pd.DataFrame, table: Table, at: pd.Timestamp) -> pd.DataFrame:
    """Drop forbidden columns and mask every event value not yet known at ``at``."""
    keep = [column.name for column in table.columns if column.kind != "forbidden"]
    result = frame[keep].copy()
    for column in table.columns:
        if column.kind != "event" or column.known_from is None:
            continue
        if column.known_from not in result:
            # Items and payments are known from their order's purchase, and only
            # rows of orders already purchased reach this function.
            if column.known_from != PURCHASED:
                raise LeakageError(f"cannot tell when {table.name}.{column.name} is known")
            continue
        known = result[column.known_from]
        hidden = known.isna() | (known > at)
        if hidden.any():
            result[column.name] = result[column.name].mask(hidden)
    return result


def snapshot(raw: RawTables, label_table: pd.DataFrame, at: pd.Timestamp) -> Snapshot:
    """Everything known at ``at``, and nothing else."""
    orders = raw.orders[raw.orders[PURCHASED] <= at]
    # Masking order does not matter: a masked "known_from" value is missing, and
    # missing already counts as not yet known.
    # A fresh 0..n-1 index, so the outcome column below attaches by position. (With the
    # original row labels, pandas would align it by label and misplace it.)
    visible_orders = _visible(orders, TABLES_BY_NAME["orders"], at).reset_index(drop=True)

    outcome = label_table.reindex(orders["order_id"])
    known = ((outcome["label_known_at"] <= at) & outcome["labelled"]).to_numpy()
    visible_orders["late"] = pd.Series(outcome["late"].to_numpy(), dtype="boolean").where(
        known, pd.NA
    )

    order_ids = orders["order_id"]
    items = _visible(raw.items[raw.items["order_id"].isin(order_ids)], TABLES_BY_NAME["items"], at)
    payments = _visible(
        raw.payments[raw.payments["order_id"].isin(order_ids)], TABLES_BY_NAME["payments"], at
    )
    return Snapshot(
        at=at,
        orders=visible_orders,
        items=items.reset_index(drop=True),
        payments=payments.reset_index(drop=True),
        customers=raw.customers,
        sellers=raw.sellers,
        products=raw.products,
        categories=raw.categories,
        geolocation=raw.geolocation,
    )


def timeline(raw: RawTables, label_table: pd.DataFrame) -> pd.DataFrame:
    """One row per order: the instant each fact about it becomes known.

    The fast feature builders work from this table instead of from snapshots.
    Every column is an instant or a value that is known from the instant beside
    it, so a builder that only ever compares these instants with the scoring time
    cannot see the future. Their agreement with ``snapshot`` is tested.

    Columns: ``purchased_at``, ``approved_at``, ``handed_at``, ``delivered_at``,
    ``promised`` (the promised date, known from purchase), ``outcome_known_at``,
    ``late`` and ``labelled``.
    """
    orders = raw.orders
    outcome = label_table.reindex(orders["order_id"])
    return pd.DataFrame(
        {
            "purchased_at": orders[PURCHASED].to_numpy(),
            "approved_at": orders[APPROVED].to_numpy(),
            "handed_at": orders[HANDED_TO_CARRIER].to_numpy(),
            "delivered_at": orders[DELIVERED].to_numpy(),
            "promised": orders[PROMISED].to_numpy(),
            "outcome_known_at": outcome["label_known_at"].to_numpy(),
            "late": outcome["late"].to_numpy(),
            "labelled": outcome["labelled"].to_numpy(),
        },
        index=pd.Index(orders["order_id"], name="order_id"),
    )


def assert_known_at(view: Snapshot) -> None:
    """Raise ``LeakageError`` if anything in ``view`` was not known at its instant.

    A value is legitimate when the moment it became known (its ``known_from``
    column) is at or before the instant. The value itself may lie in the future:
    a promised date is a future date known from purchase.
    """
    for name, frame in (("orders", view.orders), ("items", view.items)):
        table = TABLES_BY_NAME[name]
        present = set(frame.columns)
        for column in table.columns:
            if column.name not in present:
                continue
            if column.kind == "forbidden":
                raise LeakageError(f"forbidden column {table.name}.{column.name} is visible")
            if column.kind != "event" or column.known_from is None:
                continue
            if column.known_from in present:
                known = frame[column.known_from]
            elif column.known_from == PURCHASED and name == "items":
                # Items carry no purchase time; their orders must all be visible.
                visible = set(view.orders["order_id"])
                if not set(frame["order_id"]) <= visible:
                    raise LeakageError("items of orders not yet placed are visible")
                continue
            else:
                raise LeakageError(f"cannot tell when {table.name}.{column.name} is known")
            shown = frame[column.name].notna()
            unknown_then = known.isna() | (known > view.at)
            if (shown & unknown_then).any():
                raise LeakageError(
                    f"{table.name}.{column.name} is shown before it was known "
                    f"(the instant is {view.at})"
                )
