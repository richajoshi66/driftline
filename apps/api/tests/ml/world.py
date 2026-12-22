"""A tiny, hand-built world with the registry's exact columns, for tests that need no real data."""

from dataclasses import dataclass, fields
from pathlib import Path

import pandas as pd

from driftline.ml.data import RawTables
from driftline.ml.schema import TABLES_BY_NAME

T = pd.Timestamp


@dataclass
class Order:
    order_id: str
    purchased: str
    promised: str
    approved: str | None = None
    handed: str | None = None
    delivered: str | None = None
    status: str = "delivered"
    seller_id: str = "s1"
    customer_id: str | None = None
    price: float = 50.0
    customer_state: str = "SP"
    seller_state: str = "SP"
    extra_items: tuple[tuple[str, float], ...] = ()
    """More items, as (seller_id, price), after the first."""


def _ts(value: str | None) -> pd.Timestamp | None:
    return None if value is None else T(value)


def build(orders: list[Order]) -> RawTables:
    """A RawTables with one item and one payment per order."""
    order_frame = pd.DataFrame(
        {
            "order_id": [o.order_id for o in orders],
            "customer_id": [o.customer_id or f"c-{o.order_id}" for o in orders],
            "order_status": [o.status for o in orders],
            "order_purchase_timestamp": [_ts(o.purchased) for o in orders],
            "order_approved_at": [_ts(o.approved) for o in orders],
            "order_delivered_carrier_date": [_ts(o.handed) for o in orders],
            "order_delivered_customer_date": [_ts(o.delivered) for o in orders],
            "order_estimated_delivery_date": [_ts(o.promised) for o in orders],
        }
    )
    for name in order_frame.columns[3:]:
        order_frame[name] = pd.to_datetime(order_frame[name])
    item_rows = []
    for o in orders:
        limit = T(o.purchased) + pd.Timedelta(days=3)
        for number, (seller, price) in enumerate(((o.seller_id, o.price), *o.extra_items), 1):
            product = "p1" if number % 2 else "p2"
            item_rows.append((o.order_id, number, product, seller, limit, price, 10.0))
    items = pd.DataFrame(
        item_rows,
        columns=[
            "order_id",
            "order_item_id",
            "product_id",
            "seller_id",
            "shipping_limit_date",
            "price",
            "freight_value",
        ],
    )
    items["shipping_limit_date"] = pd.to_datetime(items["shipping_limit_date"])
    payments = pd.DataFrame(
        {
            "order_id": [o.order_id for o in orders],
            "payment_sequential": [1 for _ in orders],
            "payment_type": ["credit_card" for _ in orders],
            "payment_installments": [1 for _ in orders],
            "payment_value": [o.price + 10.0 for o in orders],
        }
    )
    zips = {"SP": "01037", "RJ": "20040", "BA": "40020"}
    customers = pd.DataFrame(
        {
            "customer_id": order_frame["customer_id"],
            "customer_unique_id": order_frame["customer_id"],
            "customer_zip_code_prefix": [zips.get(o.customer_state, "99999") for o in orders],
            "customer_city": "somewhere",
            "customer_state": [o.customer_state for o in orders],
        }
    )
    seller_states = {o.seller_id: o.seller_state for o in orders}
    for o in orders:
        for seller, _ in o.extra_items:
            seller_states.setdefault(seller, "SP")
    sellers = pd.DataFrame(
        {
            "seller_id": sorted(seller_states),
            "seller_zip_code_prefix": [
                zips.get(seller_states[k], "99999") for k in sorted(seller_states)
            ],
            "seller_city": "somewhere",
            "seller_state": [seller_states[k] for k in sorted(seller_states)],
        }
    )
    products = pd.DataFrame(
        {
            "product_id": ["p1", "p2"],
            "product_category_name": ["utilidades_domesticas", "moveis_decoracao"],
            "product_name_lenght": [40.0, 30.0],
            "product_description_lenght": [300.0, 200.0],
            "product_photos_qty": [1.0, 2.0],
            "product_weight_g": [500.0, 12000.0],
            "product_length_cm": [20.0, 80.0],
            "product_height_cm": [10.0, 40.0],
            "product_width_cm": [15.0, 50.0],
        }
    )
    categories = pd.DataFrame(
        {
            "product_category_name": ["utilidades_domesticas", "moveis_decoracao"],
            "product_category_name_english": ["housewares", "furniture_decor"],
        }
    )
    geolocation = pd.DataFrame(
        {
            "geolocation_zip_code_prefix": ["01037", "01037", "20040", "40020"],
            "geolocation_lat": [-23.5456, -23.5460, -22.9035, -12.9714],
            "geolocation_lng": [-46.6393, -46.6390, -43.1750, -38.5014],
            "geolocation_city": ["sao paulo", "sao paulo", "rio de janeiro", "salvador"],
            "geolocation_state": ["SP", "SP", "RJ", "BA"],
        }
    )
    return RawTables(
        orders=order_frame,
        items=items,
        payments=payments,
        customers=customers,
        sellers=sellers,
        products=products,
        categories=categories,
        geolocation=geolocation,
    )


def write_csvs(raw: RawTables, directory: Path) -> None:
    """Write the tables as the export does, plus an empty reviews file."""
    directory.mkdir(parents=True, exist_ok=True)
    for field in fields(RawTables):
        table = TABLES_BY_NAME[field.name]
        frame: pd.DataFrame = getattr(raw, field.name)
        frame.to_csv(directory / table.file, index=False, date_format="%Y-%m-%d %H:%M:%S")
    reviews = TABLES_BY_NAME["reviews"]
    header = ",".join(column.name for column in reviews.columns)
    (directory / reviews.file).write_text(header + "\n", encoding="utf-8")
