"""What is known when: every source column, and the moment it becomes known.

This registry is the single source of truth for the leakage audit
(``ml/reports/leakage-audit.md`` renders its table from here) and for the code
that enforces it:

* ``driftline.ml.data`` loads only tables that hold at least one usable column,
  and refuses a file whose columns differ from this registry.
* ``driftline.ml.asof`` builds the view that feature code sees: event columns
  are masked until they happen, and forbidden columns are never present.
* The architecture rule ``leakage-columns`` keeps the names of forbidden and
  label-source columns out of every module except this one, ``labels`` and ``asof``.

Kinds
-----
key        An identifier used for joins. Never a feature by itself.
static     Reference data treated as constant (locations, product attributes).
event      Known from the timestamp in ``known_from`` of the same row onwards.
forbidden  Never usable: written after the outcome, or a snapshot of the final state.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Literal

Kind = Literal["key", "static", "event", "forbidden"]
Moment = Literal["ordered", "handed_to_carrier"]

MOMENTS: tuple[Moment, ...] = ("ordered", "handed_to_carrier")
"""The two moments at which an order is scored, in the order they happen."""


@dataclass(frozen=True)
class Column:
    name: str
    kind: Kind
    reason: str
    known_from: str | None = None
    """For ``event`` columns: the timestamp column of the same row that says when it is known."""
    timestamp: bool = False


@dataclass(frozen=True)
class Table:
    name: str
    file: str
    columns: tuple[Column, ...]

    @property
    def usable(self) -> bool:
        """Whether anything in the table may be loaded at all."""
        return any(column.kind != "forbidden" for column in self.columns)

    def column(self, name: str) -> Column:
        for column in self.columns:
            if column.name == name:
                return column
        raise KeyError(f"{self.name}.{name} is not in the registry")


def _key(name: str, reason: str = "Identifier for joins.") -> Column:
    return Column(name, "key", reason)


def _static(name: str, reason: str) -> Column:
    return Column(name, "static", reason)


def _event(name: str, known_from: str, reason: str, *, timestamp: bool = False) -> Column:
    return Column(name, "event", reason, known_from=known_from, timestamp=timestamp)


def _forbidden(name: str, reason: str, *, timestamp: bool = False) -> Column:
    return Column(name, "forbidden", reason, timestamp=timestamp)


PURCHASED = "order_purchase_timestamp"
APPROVED = "order_approved_at"
HANDED_TO_CARRIER = "order_delivered_carrier_date"
DELIVERED = "order_delivered_customer_date"
PROMISED = "order_estimated_delivery_date"

_CATALOGUE = (
    "Catalogue attribute. The export is a single snapshot, so a later edit would leak; "
    "accepted as a residual risk because sellers rarely change these."
)

TABLES: tuple[Table, ...] = (
    Table(
        "orders",
        "olist_orders_dataset.csv",
        (
            _key("order_id"),
            _key("customer_id", "Identifier for joins. One customer_id per order."),
            _forbidden(
                "order_status",
                "The status at export time (delivered, shipped, canceled...). It encodes "
                "the outcome, so it is never a feature and never filters the population "
                "except through the label rules in labels.py.",
            ),
            _event(
                PURCHASED,
                PURCHASED,
                "The order exists from this moment. The 'ordered' scoring moment.",
                timestamp=True,
            ),
            _event(
                APPROVED,
                APPROVED,
                "Payment approval. Known from when it happens; after the 'ordered' moment.",
                timestamp=True,
            ),
            _event(
                HANDED_TO_CARRIER,
                HANDED_TO_CARRIER,
                "Handover to the carrier. The 'handed_to_carrier' scoring moment.",
                timestamp=True,
            ),
            _event(
                DELIVERED,
                DELIVERED,
                "Delivery to the customer. The label is derived from it. Masked until it "
                "happens, so it can describe other, finished orders but never the order "
                "being scored, which by definition is not yet delivered.",
                timestamp=True,
            ),
            _event(
                PROMISED,
                PURCHASED,
                "The promised date shown at checkout, known from purchase.",
                timestamp=True,
            ),
        ),
    ),
    Table(
        "items",
        "olist_order_items_dataset.csv",
        (
            _key("order_id"),
            _event("order_item_id", PURCHASED, "Item sequence number; its count is basket size."),
            _key("product_id"),
            _key("seller_id"),
            _event(
                "shipping_limit_date",
                PURCHASED,
                "The seller's handover deadline. Always 2 or more days after purchase and "
                "sometimes before approval, so it is set at purchase.",
                timestamp=True,
            ),
            _event("price", PURCHASED, "Item price at checkout."),
            _event("freight_value", PURCHASED, "Shipping charge at checkout."),
        ),
    ),
    Table(
        "payments",
        "olist_order_payments_dataset.csv",
        (
            _key("order_id"),
            _event("payment_sequential", PURCHASED, "Payment method sequence at checkout."),
            _event("payment_type", PURCHASED, "Payment method chosen at checkout."),
            _event("payment_installments", PURCHASED, "Instalments chosen at checkout."),
            _event("payment_value", PURCHASED, "Amount charged at checkout."),
        ),
    ),
    Table(
        "reviews",
        "olist_order_reviews_dataset.csv",
        (
            _forbidden("review_id", "Review identifier. The whole table is post-outcome."),
            _forbidden("order_id", "Join key of a forbidden table."),
            _forbidden(
                "review_score",
                "Written after delivery, or after the promised date when the parcel is late.",
            ),
            _forbidden("review_comment_title", "Post-outcome free text."),
            _forbidden("review_comment_message", "Post-outcome free text."),
            _forbidden(
                "review_creation_date",
                "The survey is sent at delivery or at the promised date, whichever is first. "
                "A review that exists before delivery therefore means the parcel is late.",
                timestamp=True,
            ),
            _forbidden("review_answer_timestamp", "Post-outcome.", timestamp=True),
        ),
    ),
    Table(
        "customers",
        "olist_customers_dataset.csv",
        (
            _key("customer_id"),
            _key(
                "customer_unique_id",
                "The person behind several customer_ids. History is usable only as of time.",
            ),
            _static("customer_zip_code_prefix", "Delivery address, fixed per order."),
            _static("customer_city", "Delivery address, fixed per order."),
            _static("customer_state", "Delivery address, fixed per order."),
        ),
    ),
    Table(
        "sellers",
        "olist_sellers_dataset.csv",
        (
            _key("seller_id"),
            _static("seller_zip_code_prefix", "Seller location; one value per seller."),
            _static("seller_city", "Seller location; one value per seller."),
            _static("seller_state", "Seller location; one value per seller."),
        ),
    ),
    Table(
        "products",
        "olist_products_dataset.csv",
        (
            _key("product_id"),
            _static("product_category_name", _CATALOGUE),
            _static("product_name_lenght", _CATALOGUE),
            _static("product_description_lenght", _CATALOGUE),
            _static("product_photos_qty", _CATALOGUE),
            _static("product_weight_g", _CATALOGUE),
            _static("product_length_cm", _CATALOGUE),
            _static("product_height_cm", _CATALOGUE),
            _static("product_width_cm", _CATALOGUE),
        ),
    ),
    Table(
        "categories",
        "product_category_name_translation.csv",
        (
            _key("product_category_name"),
            _static("product_category_name_english", "Translation of a category name."),
        ),
    ),
    Table(
        "geolocation",
        "olist_geolocation_dataset.csv",
        (
            _key("geolocation_zip_code_prefix"),
            _static("geolocation_lat", "Coordinates of a postcode prefix."),
            _static("geolocation_lng", "Coordinates of a postcode prefix."),
            _static("geolocation_city", "Place name of a postcode prefix."),
            _static("geolocation_state", "State of a postcode prefix."),
        ),
    ),
)

TABLES_BY_NAME: Mapping[str, Table] = {table.name: table for table in TABLES}

LABEL_SOURCE_COLUMNS = frozenset({DELIVERED, "order_status"})
"""Columns the label is built from. Only ``labels`` and ``asof`` may name them."""


def forbidden_columns() -> frozenset[str]:
    """Names of every column that may never reach a feature."""
    return frozenset(
        column.name
        for table in TABLES
        for column in table.columns
        if column.kind == "forbidden" and column.name != "order_id"
    )


def all_columns() -> Iterator[tuple[Table, Column]]:
    for table in TABLES:
        for column in table.columns:
            yield table, column
