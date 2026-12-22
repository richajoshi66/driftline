"""Load the Olist tables as the registry describes them, and refuse anything else.

``scripts/download_olist.py`` fetches the files into ``data/raw/olist``. This
module reads them with the types the registry declares and checks every header
against it, so a new or renamed column stops the pipeline instead of slipping
into a feature unaudited. Tables with no usable column (the reviews) are never
read.
"""

from dataclasses import dataclass, fields
from pathlib import Path

import pandas as pd

from driftline.ml.schema import TABLES_BY_NAME, Table


class SchemaMismatchError(ValueError):
    """A source file's columns differ from the registry."""


@dataclass(frozen=True)
class RawTables:
    """Every usable source table, exactly as exported."""

    orders: pd.DataFrame
    items: pd.DataFrame
    payments: pd.DataFrame
    customers: pd.DataFrame
    sellers: pd.DataFrame
    products: pd.DataFrame
    categories: pd.DataFrame
    geolocation: pd.DataFrame


def _dtypes(table: Table) -> dict[str, str]:
    """Identifiers and postcode prefixes stay text: a prefix such as 01037 has a leading zero."""
    return {
        column.name: "str"
        for column in table.columns
        if column.kind == "key" or column.name.endswith("zip_code_prefix")
    }


def read_table(directory: Path, table: Table) -> pd.DataFrame:
    """Read one table, checking its header against the registry first."""
    if not table.usable:
        raise SchemaMismatchError(f"{table.name} has no usable column and is never loaded")
    path = directory / table.file
    header = pd.read_csv(path, nrows=0).columns.tolist()
    expected = [column.name for column in table.columns]
    if header != expected:
        unexpected = sorted(set(header) - set(expected))
        missing = sorted(set(expected) - set(header))
        raise SchemaMismatchError(
            f"{table.file}: columns differ from the registry "
            f"(unexpected: {unexpected or 'none'}, missing: {missing or 'none'})"
        )
    timestamps = [column.name for column in table.columns if column.timestamp]
    frame = pd.read_csv(path, dtype=_dtypes(table))
    for name in timestamps:
        frame[name] = pd.to_datetime(frame[name], format="%Y-%m-%d %H:%M:%S")
    return frame


def load_raw(directory: Path) -> RawTables:
    """Load every usable table from ``directory``."""
    frames = {
        field.name: read_table(directory, TABLES_BY_NAME[field.name]) for field in fields(RawTables)
    }
    return RawTables(**frames)
