"""The features again, computed the slow and obvious way from an as-of snapshot.

This is the test oracle for ``driftline.ml.features``. It shares no code with it.
Each feature is a direct filter over ``asof.snapshot(raw, labels, t)``, the
world as it was known at the scoring instant, so it cannot see the future.
"""

import math
from typing import Any

import numpy as np
import pandas as pd

from driftline.ml.asof import Snapshot

DAY = pd.Timedelta(days=1)
SMOOTHING = 20.0
FALLBACK_PRIOR = 0.08


def _days(delta: Any) -> float:
    return float(pd.Timedelta(delta).total_seconds()) / 86_400


def _text(value: Any) -> str:
    return "unknown" if pd.isna(value) else str(value)


def _smoothed(rows: pd.DataFrame, prior: float) -> float:
    return (float(rows["late"].sum()) + SMOOTHING * prior) / (len(rows) + SMOOTHING)


def reference_features(view: Snapshot, order_id: str, moment: str) -> dict[str, Any]:
    t = view.at
    orders = view.orders.set_index("order_id")
    me = orders.loc[order_id]

    products = view.products.merge(view.categories, on="product_category_name", how="left")
    items = view.items.merge(products, on="product_id", how="left")
    mine = items[items["order_id"] == order_id].sort_values("order_item_id")

    customers = view.customers.set_index("customer_id")
    sellers = view.sellers.set_index("seller_id")
    primary = (
        view.items.sort_values(["order_id", "order_item_id"])
        .drop_duplicates("order_id")
        .set_index("order_id")["seller_id"]
    )

    purchased = me["order_purchase_timestamp"]
    limit = mine["shipping_limit_date"].max()
    dearest = mine.sort_values(["price", "order_item_id"], ascending=[False, True]).iloc[0]
    payments = view.payments[view.payments["order_id"] == order_id].sort_values(
        "payment_sequential"
    )

    geo = view.geolocation.groupby("geolocation_zip_code_prefix")[
        ["geolocation_lat", "geolocation_lng"]
    ].median()
    customer_zip = customers.loc[me["customer_id"], "customer_zip_code_prefix"]
    seller_id = mine.iloc[0]["seller_id"]
    seller_zip = sellers.loc[seller_id, "seller_zip_code_prefix"]
    if customer_zip in geo.index and seller_zip in geo.index:
        lat1, lng1 = (math.radians(v) for v in geo.loc[customer_zip])
        lat2, lng2 = (math.radians(v) for v in geo.loc[seller_zip])
        a = (
            math.sin((lat2 - lat1) / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
        )
        distance = 2 * 6371.0 * math.asin(math.sqrt(a))
    else:
        distance = math.nan

    weights = mine["product_weight_g"]
    volumes = mine["product_length_cm"] * mine["product_height_cm"] * mine["product_width_cm"]
    my_state = str(customers.loc[me["customer_id"], "customer_state"])
    my_seller_state = (
        str(sellers.loc[primary[order_id], "seller_state"])
        if order_id in primary.index
        else "unknown"
    )
    row: dict[str, Any] = {
        "promise_days": _days(me["order_estimated_delivery_date"] + DAY - t),
        "purchase_hour": purchased.hour,
        "purchase_weekday": purchased.weekday(),
        "n_items": float(len(mine)),
        "n_sellers": float(mine["seller_id"].nunique()),
        "total_price": float(mine["price"].sum()),
        "total_freight": float(mine["freight_value"].sum()),
        "freight_share": float(
            mine["freight_value"].sum() / (mine["price"].sum() + mine["freight_value"].sum())
        ),
        "weight_kg": float(weights.sum()) / 1000 if weights.notna().any() else math.nan,
        "volume_l": float(volumes.sum()) / 1000 if volumes.notna().any() else math.nan,
        "limit_days": _days(limit - purchased),
        "category": _text(dearest["product_category_name_english"]),
        "payment_type": _text(payments.iloc[0]["payment_type"]) if len(payments) else "unknown",
        "installments": float(payments["payment_installments"].max())
        if len(payments)
        else math.nan,
        "customer_state": my_state,
        "seller_state": my_seller_state,
        "same_state": float(my_state == my_seller_state),
        "distance_km": distance,
    }
    if moment == "handed_to_carrier":
        approved = me["order_approved_at"]
        row["approval_hours"] = (
            math.nan if pd.isna(approved) else (approved - purchased).total_seconds() / 3600
        )
        row["handover_days"] = _days(t - purchased)
        row["handover_vs_limit_days"] = _days(t - limit)

    # Every visible order, labelled with its primary seller and both states.
    context = orders.copy()
    context["seller"] = primary.reindex(context.index).fillna("unknown")
    context["seller_state"] = (
        sellers["seller_state"].reindex(context["seller"]).fillna("unknown").to_numpy()
    )
    context["customer_state"] = (
        customers["customer_state"].reindex(context["customer_id"]).to_numpy()
    )
    my_seller = primary.get(order_id, "unknown")

    # Outcomes visible in the snapshot are exactly the known, labelled ones.
    known = context[context["late"].notna()].copy()
    known["known_at"] = known["order_estimated_delivery_date"] + DAY

    def within(frame: pd.DataFrame, column: str, days: int) -> pd.DataFrame:
        return frame[(frame[column] > t - pd.Timedelta(days=days)) & (frame[column] <= t)]

    in_prior = within(known, "known_at", 90)
    prior = float(in_prior["late"].mean()) if len(in_prior) else FALLBACK_PRIOR
    last14 = within(known, "known_at", 14)
    row["global_late_rate_14d"] = float(last14["late"].mean()) if len(last14) else math.nan

    seller_known = in_prior[in_prior["seller"] == my_seller]
    row["seller_known_90d"] = float(len(seller_known))
    row["seller_late_rate_90d"] = _smoothed(seller_known, prior)
    placed = within(context, "order_purchase_timestamp", 30)
    row["seller_orders_30d"] = float((placed["seller"] == my_seller).sum())
    handed = context[context["order_delivered_carrier_date"].notna()].copy()
    handed = handed[handed["order_delivered_carrier_date"] >= handed["order_purchase_timestamp"]]
    handed["handover_days"] = (
        handed["order_delivered_carrier_date"] - handed["order_purchase_timestamp"]
    ).dt.total_seconds() / 86_400
    seller_handed = within(handed, "order_delivered_carrier_date", 60)
    seller_handed = seller_handed[seller_handed["seller"] == my_seller]
    row["seller_handover_days_60d"] = (
        float(seller_handed["handover_days"].mean()) if len(seller_handed) else math.nan
    )

    dest = within(known, "known_at", 30)
    row["dest_late_rate_30d"] = _smoothed(dest[dest["customer_state"] == my_state], prior)
    lane = in_prior[
        (in_prior["customer_state"] == my_state) & (in_prior["seller_state"] == my_seller_state)
    ]
    row["lane_late_rate_90d"] = _smoothed(lane, prior)

    row["global_orders_7d"] = float(len(within(orders, "order_purchase_timestamp", 7)))
    recent_handed = within(handed, "order_delivered_carrier_date", 7)
    row["global_handover_hours_7d"] = (
        float(recent_handed["handover_days"].mean() * 24) if len(recent_handed) else math.nan
    )
    delivered = orders[orders["order_delivered_customer_date"].notna()]
    transit = delivered[
        delivered["order_delivered_carrier_date"].notna()
        & (delivered["order_delivered_carrier_date"] < delivered["order_delivered_customer_date"])
    ]
    transit = within(transit, "order_delivered_customer_date", 14)
    row["global_transit_days_14d"] = (
        float(
            (transit["order_delivered_customer_date"] - transit["order_delivered_carrier_date"])
            .dt.total_seconds()
            .mean()
            / 86_400
        )
        if len(transit)
        else math.nan
    )
    # Only events in a possible order: handover after purchase, delivery after handover.
    possible = delivered[
        delivered["order_delivered_carrier_date"].notna()
        & (delivered["order_delivered_carrier_date"] < delivered["order_delivered_customer_date"])
    ]
    deliveries = len(within(possible, "order_delivered_customer_date", 7))
    handovers = len(within(handed, "order_delivered_carrier_date", 7))
    row["global_throughput_7d"] = deliveries / max(handovers, 1)
    return row


def same(a: Any, b: Any) -> bool:
    """Equal, with floats compared to a tight tolerance and missing equal to missing."""
    if isinstance(a, str) or isinstance(b, str):
        return bool(a == b)
    a, b = float(a), float(b)
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return bool(np.isclose(a, b, rtol=1e-9, atol=1e-9))
