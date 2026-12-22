"""Features for each order, as of its scoring moment, computed fast.

Every feature is defined twice. Here, with sorted arrays and cumulative sums,
fast enough for 100,000 orders. And in ``tests/ml/reference_features.py``,
naively, one order at a time, from ``asof.snapshot``. A test checks that the two
agree on every order of random worlds and of a sample of the real data. This
module never names a forbidden or label-source column (the ``leakage-columns``
rule); it sees delivery and outcome instants only through ``asof.timeline``.

Three groups:

* **The order itself**, all known from purchase: promise window, basket,
  price, freight, weight, volume, category, payment, places, distance, the
  seller's handover deadline. At handover, also how the order is going so far.
* **History of comparable orders**: late rates of this seller, this
  destination state and this lane, counted only from outcomes already known and
  smoothed toward the overall rate; the seller's recent volume and handover speed.
* **System signals that react fast**: recent volume, handover delays, transit
  times and deliveries per handover. Late rates lag by a whole promise window;
  these do not.

Windows are half-open on the left: ``(t - width, t]``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from driftline.ml.asof import timeline
from driftline.ml.data import RawTables
from driftline.ml.labels import moment_time
from driftline.ml.schema import Moment

Kind = Literal["numeric", "categorical"]

SMOOTHING = 20.0
"""Pseudo-count of the smoothed rates: a seller with few known outcomes stays near the prior."""
PRIOR_WINDOW_DAYS = 90
FALLBACK_PRIOR = 0.08
"""Used only when no outcome at all is known in the prior window (the first weeks of data)."""
MISSING = "unknown"

DAY = 86_400
HOUR = 3_600
NEVER = np.iinfo(np.int64).max // 4
"""A missing instant, in seconds: later than any window, so it never falls inside one."""


@dataclass(frozen=True)
class Feature:
    name: str
    kind: Kind
    description: str
    handover_only: bool = False


FEATURES: tuple[Feature, ...] = (
    Feature(
        "promise_days", "numeric", "Days from the scoring moment to the end of the promised day"
    ),
    Feature("purchase_hour", "numeric", "Hour of day of the purchase"),
    Feature("purchase_weekday", "numeric", "Day of week of the purchase, Monday = 0"),
    Feature("n_items", "numeric", "Items in the order"),
    Feature("n_sellers", "numeric", "Distinct sellers in the order"),
    Feature("total_price", "numeric", "Sum of item prices"),
    Feature("total_freight", "numeric", "Sum of freight charges"),
    Feature("freight_share", "numeric", "Freight as a share of price plus freight"),
    Feature("weight_kg", "numeric", "Total catalogue weight"),
    Feature("volume_l", "numeric", "Total catalogue volume in litres"),
    Feature("limit_days", "numeric", "Days from purchase to the seller's handover deadline"),
    Feature("category", "categorical", "Category of the most expensive item"),
    Feature("payment_type", "categorical", "First payment method"),
    Feature("installments", "numeric", "Largest number of instalments"),
    Feature("customer_state", "categorical", "Destination state"),
    Feature("seller_state", "categorical", "State of the primary seller (the first item's)"),
    Feature("same_state", "numeric", "1 when seller and customer are in the same state"),
    Feature("distance_km", "numeric", "Great-circle distance between postcode centroids"),
    Feature(
        "approval_hours", "numeric", "Hours from purchase to payment approval", handover_only=True
    ),
    Feature("handover_days", "numeric", "Days from purchase to handover", handover_only=True),
    Feature(
        "handover_vs_limit_days",
        "numeric",
        "Days the handover came after the seller's deadline (negative: before)",
        handover_only=True,
    ),
    Feature("seller_known_90d", "numeric", "Seller's orders with a known outcome, last 90 days"),
    Feature("seller_late_rate_90d", "numeric", "Seller's smoothed late rate, last 90 days"),
    Feature("seller_orders_30d", "numeric", "Seller's orders placed, last 30 days"),
    Feature("seller_handover_days_60d", "numeric", "Seller's mean days to handover, last 60 days"),
    Feature("dest_late_rate_30d", "numeric", "Smoothed late rate into the state, last 30 days"),
    Feature("lane_late_rate_90d", "numeric", "Smoothed late rate on the state pair, last 90 days"),
    Feature("global_late_rate_14d", "numeric", "Late rate of all known outcomes, last 14 days"),
    Feature("global_orders_7d", "numeric", "Orders placed on the platform, last 7 days"),
    Feature("global_handover_hours_7d", "numeric", "Mean hours to handover, last 7 days"),
    Feature("global_transit_days_14d", "numeric", "Mean days handover to delivery, last 14 days"),
    Feature(
        "global_throughput_7d",
        "numeric",
        "Deliveries per handover, last 7 days (events in a possible order only)",
    ),
)


def feature_names(moment: Moment) -> list[str]:
    return [f.name for f in FEATURES if moment == "handed_to_carrier" or not f.handover_only]


def categorical_names(moment: Moment) -> list[str]:
    names = set(feature_names(moment))
    return [f.name for f in FEATURES if f.kind == "categorical" and f.name in names]


# Window queries over sorted events --------------------------------------------------------


def _seconds(values: pd.Series | np.ndarray) -> np.ndarray:
    """Instants as integer seconds; missing instants become a sentinel that never matches."""
    series = pd.Series(values)
    out = np.full(len(series), NEVER, dtype=np.int64)
    present = series.notna().to_numpy()
    out[present] = series[present].astype("datetime64[s]").astype(np.int64).to_numpy()
    return out


class Events:
    """Instants with a group and a value, answering "how many, and what sum, in a window"."""

    SPAN = 10**10  # larger than any instant in seconds, so group * SPAN + time sorts by group

    def __init__(self, groups: np.ndarray, times: np.ndarray, values: np.ndarray) -> None:
        keep = times < NEVER
        groups, times, values = groups[keep], times[keep], values[keep]
        order = np.lexsort((times, groups))
        self._keys = groups[order].astype(np.int64) * self.SPAN + times[order]
        self._sums = np.concatenate([[0.0], np.cumsum(values[order].astype(float))])

    def window(
        self, groups: np.ndarray, at: np.ndarray, width: int
    ) -> tuple[np.ndarray, np.ndarray]:
        base = groups.astype(np.int64) * self.SPAN
        hi = np.searchsorted(self._keys, base + at, side="right")
        lo = np.searchsorted(self._keys, base + at - width, side="right")
        return hi - lo, self._sums[hi] - self._sums[lo]


def _codes(*columns: pd.Series) -> list[np.ndarray]:
    """One integer code per distinct value, shared across the columns."""
    filled = [c.fillna(MISSING).astype(str).to_numpy() for c in columns]
    _, inverse = np.unique(np.concatenate(filled), return_inverse=True)
    out, start = [], 0
    for values in filled:
        out.append(inverse[start : start + len(values)])
        start += len(values)
    return out


# Per-order facts known from purchase -----------------------------------------------------


def _haversine_km(lat1: pd.Series, lng1: pd.Series, lat2: pd.Series, lng2: pd.Series) -> pd.Series:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dlat, dlng = p2 - p1, np.radians(lng2) - np.radians(lng1)
    a = np.sin(dlat / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlng / 2) ** 2
    return pd.Series(2 * 6371.0 * np.arcsin(np.sqrt(a)), index=lat1.index)


def order_facts(raw: RawTables) -> pd.DataFrame:
    """Everything about each order that is fixed at purchase, indexed by ``order_id``."""
    products = raw.products.merge(raw.categories, on="product_category_name", how="left")
    products["volume_l"] = (
        products["product_length_cm"] * products["product_height_cm"] * products["product_width_cm"]
    ) / 1000
    items = raw.items.merge(
        products[["product_id", "product_weight_g", "volume_l", "product_category_name_english"]],
        on="product_id",
        how="left",
    )
    grouped = items.groupby("order_id")
    facts = pd.DataFrame(
        {
            "n_items": grouped.size(),
            "n_sellers": grouped["seller_id"].nunique(),
            "total_price": grouped["price"].sum(),
            "total_freight": grouped["freight_value"].sum(),
            "weight_kg": grouped["product_weight_g"].sum(min_count=1) / 1000,
            "volume_l": grouped["volume_l"].sum(min_count=1),
            "limit_at": grouped["shipping_limit_date"].max(),
        }
    )
    first = items.sort_values(["order_id", "order_item_id"]).drop_duplicates("order_id")
    facts["seller_id"] = first.set_index("order_id")["seller_id"]
    dearest = items.sort_values(
        ["order_id", "price", "order_item_id"], ascending=[True, False, True]
    )
    facts["category"] = dearest.drop_duplicates("order_id").set_index("order_id")[
        "product_category_name_english"
    ]

    payments = raw.payments.sort_values(["order_id", "payment_sequential"])
    facts["payment_type"] = payments.drop_duplicates("order_id").set_index("order_id")[
        "payment_type"
    ]
    facts["installments"] = payments.groupby("order_id")["payment_installments"].max()

    orders = raw.orders.set_index("order_id")
    customers = raw.customers.set_index("customer_id")
    facts = facts.reindex(orders.index)
    facts["customer_state"] = customers["customer_state"].reindex(orders["customer_id"]).to_numpy()
    customer_zip = customers["customer_zip_code_prefix"].reindex(orders["customer_id"]).to_numpy()
    sellers = raw.sellers.set_index("seller_id")
    facts["seller_state"] = sellers["seller_state"].reindex(facts["seller_id"]).to_numpy()
    seller_zip = sellers["seller_zip_code_prefix"].reindex(facts["seller_id"]).to_numpy()

    centroids = raw.geolocation.groupby("geolocation_zip_code_prefix")[
        ["geolocation_lat", "geolocation_lng"]
    ].median()
    c = centroids.reindex(customer_zip)
    s = centroids.reindex(seller_zip)
    facts["distance_km"] = _haversine_km(
        pd.Series(c["geolocation_lat"].to_numpy(), index=facts.index),
        pd.Series(c["geolocation_lng"].to_numpy(), index=facts.index),
        pd.Series(s["geolocation_lat"].to_numpy(), index=facts.index),
        pd.Series(s["geolocation_lng"].to_numpy(), index=facts.index),
    )
    return facts


# The builder -------------------------------------------------------------------------------


def _rate(late: np.ndarray, known: np.ndarray, prior: np.ndarray) -> np.ndarray:
    rate: np.ndarray = (late + SMOOTHING * prior) / (known + SMOOTHING)
    return rate


def _mean(count: np.ndarray, total: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(count > 0, total / np.maximum(count, 1), np.nan)


def build_features(
    raw: RawTables,
    label_table: pd.DataFrame,
    moment: Moment,
    order_ids: Sequence[str] | pd.Index,
) -> pd.DataFrame:
    """Features of ``order_ids`` at ``moment``, indexed by ``order_id``, plus ``moment_time``."""
    tl = timeline(raw, label_table)
    facts = order_facts(raw)
    ids = pd.Index(order_ids, name="order_id")
    at_time = moment_time(raw.orders, moment).set_axis(raw.orders["order_id"]).reindex(ids)
    at = _seconds(at_time)
    own = tl.reindex(ids)
    f = facts.reindex(ids)

    out = pd.DataFrame(index=ids)
    out["moment_time"] = at_time.to_numpy()
    end_of_promise = own["promised"] + pd.Timedelta(days=1)
    out["promise_days"] = (end_of_promise - at_time).dt.total_seconds().to_numpy() / DAY
    out["purchase_hour"] = own["purchased_at"].dt.hour.to_numpy()
    out["purchase_weekday"] = own["purchased_at"].dt.day_of_week.to_numpy()
    for name in ("n_items", "n_sellers", "total_price", "total_freight", "weight_kg", "volume_l"):
        out[name] = f[name].to_numpy(dtype=float)
    out["freight_share"] = (f["total_freight"] / (f["total_price"] + f["total_freight"])).to_numpy()
    out["limit_days"] = (f["limit_at"] - own["purchased_at"]).dt.total_seconds().to_numpy() / DAY
    for name in ("category", "payment_type", "customer_state", "seller_state"):
        out[name] = f[name].fillna(MISSING).astype(str).to_numpy()
    out["installments"] = f["installments"].to_numpy(dtype=float)
    out["same_state"] = (f["customer_state"] == f["seller_state"]).astype(float).to_numpy()
    out["distance_km"] = f["distance_km"].to_numpy(dtype=float)

    if moment == "handed_to_carrier":
        approved = own["approved_at"].where(own["approved_at"] <= at_time)
        out["approval_hours"] = (
            approved - own["purchased_at"]
        ).dt.total_seconds().to_numpy() / HOUR
        out["handover_days"] = (at_time - own["purchased_at"]).dt.total_seconds().to_numpy() / DAY
        out["handover_vs_limit_days"] = (
            at_time - f["limit_at"]
        ).dt.total_seconds().to_numpy() / DAY

    # History and system signals. Events come from every order, whatever happened to it
    # later: whether an order will be canceled is not known when it is placed.
    every = facts.reindex(tl.index)
    purchased = _seconds(tl["purchased_at"])
    handed = _seconds(tl["handed_at"])
    delivered = _seconds(tl["delivered_at"])
    known_at = _seconds(tl["outcome_known_at"])
    labelled = tl["labelled"].to_numpy(dtype=bool)
    late = tl["late"].to_numpy(dtype=float)
    ones = np.ones(len(tl))

    zero_query = np.zeros(len(ids), dtype=np.int64)
    zero_event = np.zeros(int(labelled.sum()), dtype=np.int64)

    # Outcomes enter a rate only once known, and only for orders that have a label.
    outcomes_t = known_at[labelled]
    outcomes_late = late[labelled]
    overall = Events(zero_event, outcomes_t, outcomes_late)
    n_prior, late_prior = overall.window(zero_query, at, PRIOR_WINDOW_DAYS * DAY)
    prior = np.where(n_prior > 0, late_prior / np.maximum(n_prior, 1), FALLBACK_PRIOR)
    n14, late14 = overall.window(zero_query, at, 14 * DAY)
    out["global_late_rate_14d"] = _mean(n14, late14)

    seller_q, seller_e = _codes(f["seller_id"], every["seller_id"])
    by_seller = Events(seller_e[labelled], outcomes_t, outcomes_late)
    n_s, late_s = by_seller.window(seller_q, at, 90 * DAY)
    out["seller_known_90d"] = n_s.astype(float)
    out["seller_late_rate_90d"] = _rate(late_s, n_s, prior)
    out["seller_orders_30d"] = (
        Events(seller_e, purchased, ones).window(seller_q, at, 30 * DAY)[0].astype(float)
    )
    valid_handover = (handed < NEVER) & (handed >= purchased)
    handover_days = np.where(valid_handover, (handed - purchased) / DAY, np.nan)
    n_h, sum_h = Events(
        seller_e[valid_handover], handed[valid_handover], handover_days[valid_handover]
    ).window(seller_q, at, 60 * DAY)
    out["seller_handover_days_60d"] = _mean(n_h, sum_h)

    dest_q, dest_e = _codes(f["customer_state"], every["customer_state"])
    n_d, late_d = Events(dest_e[labelled], outcomes_t, outcomes_late).window(dest_q, at, 30 * DAY)
    out["dest_late_rate_30d"] = _rate(late_d, n_d, prior)

    lane_q, lane_e = _codes(
        f["seller_state"].fillna(MISSING).astype(str)
        + ">"
        + f["customer_state"].fillna(MISSING).astype(str),
        every["seller_state"].fillna(MISSING).astype(str)
        + ">"
        + every["customer_state"].fillna(MISSING).astype(str),
    )
    n_l, late_l = Events(lane_e[labelled], outcomes_t, outcomes_late).window(lane_q, at, 90 * DAY)
    out["lane_late_rate_90d"] = _rate(late_l, n_l, prior)

    zeros = np.zeros(len(tl), dtype=np.int64)
    out["global_orders_7d"] = (
        Events(zeros, purchased, ones).window(zero_query, at, 7 * DAY)[0].astype(float)
    )
    n_gh, sum_gh = Events(
        zeros[valid_handover], handed[valid_handover], handover_days[valid_handover] * 24
    ).window(zero_query, at, 7 * DAY)
    out["global_handover_hours_7d"] = _mean(n_gh, sum_gh)
    valid_transit = (handed < delivered) & (delivered < NEVER)
    transit = np.where(valid_transit, (delivered - handed) / DAY, np.nan)
    n_t, sum_t = Events(
        zeros[valid_transit], delivered[valid_transit], transit[valid_transit]
    ).window(zero_query, at, 14 * DAY)
    out["global_transit_days_14d"] = _mean(n_t, sum_t)
    # Only events in a possible order count. 166 orders have a handover recorded before
    # their purchase; counting it at its recorded time would count an order not yet placed.
    deliveries = Events(zeros[valid_transit], delivered[valid_transit], ones[valid_transit]).window(
        zero_query, at, 7 * DAY
    )[0]
    handovers = Events(zeros[valid_handover], handed[valid_handover], ones[valid_handover]).window(
        zero_query, at, 7 * DAY
    )[0]
    out["global_throughput_7d"] = deliveries / np.maximum(handovers, 1)

    return out[["moment_time", *feature_names(moment)]]
