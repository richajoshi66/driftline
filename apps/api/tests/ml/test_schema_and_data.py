"""The registry is complete and consistent, and the loader refuses anything it does not describe."""

from pathlib import Path

import pandas as pd
import pytest

from driftline.ml.data import SchemaMismatchError, load_raw, read_table
from driftline.ml.schema import TABLES, TABLES_BY_NAME, all_columns, forbidden_columns
from tests.ml.world import Order, build, write_csvs


def test_every_event_column_says_when_it_is_known_by_a_timestamp_of_the_orders() -> None:
    orders = TABLES_BY_NAME["orders"]
    order_timestamps = {column.name for column in orders.columns if column.timestamp}
    for table, column in all_columns():
        if column.kind == "event":
            assert column.known_from in order_timestamps, f"{table.name}.{column.name}"
        else:
            assert column.known_from is None, f"{table.name}.{column.name}"


def test_column_names_are_unique_within_each_table() -> None:
    for table in TABLES:
        names = [column.name for column in table.columns]
        assert len(names) == len(set(names)), table.name


def test_the_reviews_and_the_final_status_are_forbidden() -> None:
    assert not TABLES_BY_NAME["reviews"].usable
    assert {"order_status", "review_score", "review_creation_date"} <= forbidden_columns()
    assert "order_id" not in forbidden_columns()


def test_a_table_column_can_be_looked_up_and_an_unknown_one_is_an_error() -> None:
    orders = TABLES_BY_NAME["orders"]

    assert orders.column("order_status").kind == "forbidden"
    with pytest.raises(KeyError, match=r"orders\.order_mood"):
        orders.column("order_mood")


@pytest.fixture
def export(tmp_path: Path) -> Path:
    raw = build([Order("o1", "2017-03-01 10:00:00", "2017-03-20", delivered="2017-03-10 15:00:00")])
    write_csvs(raw, tmp_path)
    return tmp_path


def test_the_loader_reads_every_usable_table_with_registry_types(export: Path) -> None:
    raw = load_raw(export)

    assert raw.orders.loc[0, "order_id"] == "o1"
    assert raw.orders["order_purchase_timestamp"].dtype.kind == "M"
    assert raw.orders.loc[0, "order_delivered_customer_date"] == pd.Timestamp("2017-03-10 15:00")
    # A postcode prefix keeps its leading zero.
    assert raw.customers.loc[0, "customer_zip_code_prefix"] == "01037"


def test_the_loader_refuses_a_file_with_an_unaudited_column(export: Path) -> None:
    path = export / TABLES_BY_NAME["orders"].file
    frame = pd.read_csv(path)
    frame["order_delivery_score"] = 1
    frame.to_csv(path, index=False)

    with pytest.raises(SchemaMismatchError, match="unexpected: \\['order_delivery_score'\\]"):
        load_raw(export)


def test_the_loader_refuses_a_file_with_a_missing_column(export: Path) -> None:
    path = export / TABLES_BY_NAME["sellers"].file
    pd.read_csv(path).drop(columns=["seller_state"]).to_csv(path, index=False)

    with pytest.raises(SchemaMismatchError, match="missing: \\['seller_state'\\]"):
        load_raw(export)


def test_the_reviews_are_never_read(export: Path) -> None:
    with pytest.raises(SchemaMismatchError, match="never loaded"):
        read_table(export, TABLES_BY_NAME["reviews"])
