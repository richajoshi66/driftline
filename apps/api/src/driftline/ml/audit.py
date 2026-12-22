"""Measure the data behind the leakage audit, and keep the audit document in step.

From ``apps/api``, after ``scripts/download_olist.py``::

    uv run python -m driftline.ml.audit            # profile the data, update the document
    uv run python -m driftline.ml.audit --check    # fail if the document is out of date

The profile is written to ``ml/reports/data-profile.json``. The column table and
the population funnel in ``ml/reports/leakage-audit.md`` are rendered between
``<!-- generated:NAME -->`` markers, from the registry and from that profile, so
the document cannot drift from the code or invent a number. ``--check`` needs no
data: it re-renders from the registry and the committed profile.

This is the one module that opens the reviews table, and only to measure why it
is forbidden.
"""

import argparse
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd

from driftline.ml import paths
from driftline.ml.data import RawTables, load_raw
from driftline.ml.labels import FIRST_PURCHASE, LAST_PROMISE, labels, population
from driftline.ml.schema import (
    APPROVED,
    DELIVERED,
    HANDED_TO_CARRIER,
    MOMENTS,
    PROMISED,
    PURCHASED,
    TABLES,
    TABLES_BY_NAME,
)

DOCUMENT = "leakage-audit.md"
PROFILE = "data-profile.json"

_KIND_LABEL = {
    "key": "key",
    "static": "static",
    "event": "known from `{known_from}`",
    "forbidden": "**forbidden**",
}


def render_columns() -> str:
    """The registry as a Markdown table: every column, when it is known, and why."""
    lines = ["| Table | Column | Availability | Why |", "|---|---|---|---|"]
    for table in TABLES:
        for column in table.columns:
            kind = _KIND_LABEL[column.kind].format(known_from=column.known_from)
            reason = column.reason.replace("|", "\\|")
            lines.append(f"| {table.name} | `{column.name}` | {kind} | {reason} |")
    return "\n".join(lines)


def _rate(late: int, total: int) -> str:
    return f"{late / total:.1%}" if total else "n/a"


def render_population(profile: Mapping[str, Any]) -> str:
    """The funnel from every order to the orders scored at each moment."""
    blocks = []
    for moment in MOMENTS:
        entry = profile["populations"][moment]
        lines = [
            f"**Scored at `{moment}`**",
            "",
            "| Step | Orders |",
            "|---|---:|",
            f"| All orders in the export | {entry['total']:,} |",
        ]
        lines += [
            f"| minus {reason} | {count:,} |" for reason, count in entry["exclusions"].items()
        ]
        outcomes = entry["outcomes"]
        lines += [
            f"| **Scored** | **{entry['scored']:,}** |",
            "",
            f"Outcomes: {outcomes['on_time']:,} on time, {outcomes['late']:,} delivered late, "
            f"{outcomes['not_delivered']:,} never delivered. "
            f"Late (either way): {entry['late']:,}, {_rate(entry['late'], entry['scored'])}.",
        ]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def render_evidence(profile: Mapping[str, Any]) -> str:
    """The measurements the audit's decisions rest on."""
    a, r = profile["anomalies"], profile["reviews"]
    early, reviewed = r["before_delivery"], r["with_delivery"]
    rows = [
        ("Orders whose handover is recorded before purchase", f"{a['handover_before_purchase']:,}"),
        (
            "Orders whose delivery is recorded at or before handover",
            f"{a['delivery_before_handover']:,}",
        ),
        ("Orders approved before purchase", f"{a['approval_before_purchase']:,}"),
        (
            "Reviews created before the parcel arrived",
            f"{early:,} of {reviewed:,} ({_rate(early, reviewed)})",
        ),
        ("Late rate of those orders", f"{r['late_rate_when_before_delivery']:.1%}"),
        (
            "Late rate of orders reviewed after delivery",
            f"{r['late_rate_when_after_delivery']:.1%}",
        ),
        ("Promise days after purchase, minimum", str(profile["promise_days"]["min"])),
    ]
    months = [
        f"| {m['month']} | {m['orders']:,} | {m['late']:,} | {_rate(m['late'], m['orders'])} |"
        for m in profile["censoring"]["late_by_promise_month"]
    ]
    return "\n".join(
        [
            "| Measurement | Value |",
            "|---|---:|",
            *(f"| {name} | {value} |" for name, value in rows),
            "",
            "Late rate by promised month at the end of the export (delivered orders, as exported):",
            "",
            "| Promised month | Delivered orders | Late | Late rate |",
            "|---|---:|---:|---:|",
            *months,
        ]
    )


def _reviews(directory: Path, orders: pd.DataFrame) -> dict[str, Any]:
    reviews = pd.read_csv(
        directory / TABLES_BY_NAME["reviews"].file,
        usecols=["order_id", "review_creation_date"],
        parse_dates=["review_creation_date"],
    )
    joined = reviews.merge(orders[["order_id", DELIVERED, PROMISED]], on="order_id")
    delivered = joined[joined[DELIVERED].notna()]
    early = delivered["review_creation_date"] < delivered[DELIVERED]
    late = delivered[DELIVERED].dt.normalize() > delivered[PROMISED]
    return {
        "with_delivery": len(delivered),
        "before_delivery": int(early.sum()),
        "late_rate_when_before_delivery": float(late[early].mean()),
        "late_rate_when_after_delivery": float(late[~early].mean()),
    }


def profile(raw: RawTables, directory: Path) -> dict[str, Any]:
    """Every number the audit document quotes."""
    orders = raw.orders
    label_table = labels(orders)
    source_path = directory / "SOURCE.json"
    source = json.loads(source_path.read_text(encoding="utf-8")) if source_path.exists() else {}

    populations: dict[str, Any] = {}
    for moment in MOMENTS:
        scored = population(orders, moment)
        outcome = label_table.loc[scored.order_ids, "outcome"]
        counts = outcome.value_counts()
        populations[moment] = {
            "total": scored.total,
            "exclusions": scored.exclusions,
            "scored": len(scored.order_ids),
            "late": int(label_table.loc[scored.order_ids, "late"].sum()),
            "outcomes": {k: int(counts.get(k, 0)) for k in ("on_time", "late", "not_delivered")},
        }

    delivered = orders[orders[DELIVERED].notna()]
    by_month = (
        delivered.assign(
            month=delivered[PROMISED].dt.strftime("%Y-%m"),
            late=delivered[DELIVERED].dt.normalize() > delivered[PROMISED],
        )
        .groupby("month")["late"]
        .agg(["size", "sum"])
        .tail(6)
    )
    promise_days = (orders[PROMISED] - orders[PURCHASED].dt.normalize()).dt.days
    return {
        "source": {k: source.get(k) for k in ("dataset", "version", "licence", "sha256")},
        "rows": {
            name: len(getattr(raw, name))
            for name in ("orders", "items", "payments", "customers", "sellers", "products")
        },
        "purchases": {
            "first": str(orders[PURCHASED].min()),
            "last": str(orders[PURCHASED].max()),
        },
        "window": {
            "first_purchase": str(FIRST_PURCHASE.date()),
            "last_promise": str(LAST_PROMISE.date()),
        },
        "status": {str(k): int(v) for k, v in orders["order_status"].value_counts().items()},
        "populations": populations,
        "anomalies": {
            "handover_before_purchase": int((orders[HANDED_TO_CARRIER] < orders[PURCHASED]).sum()),
            "delivery_before_handover": int((orders[DELIVERED] <= orders[HANDED_TO_CARRIER]).sum()),
            "approval_before_purchase": int((orders[APPROVED] < orders[PURCHASED]).sum()),
        },
        "promise_days": {"min": int(promise_days.min()), "median": float(promise_days.median())},
        "censoring": {
            "late_by_promise_month": [
                {"month": str(month), "orders": int(row["size"]), "late": int(row["sum"])}
                for month, row in by_month.iterrows()
            ]
        },
        "reviews": _reviews(directory, orders),
    }


_BLOCK = re.compile(r"<!-- generated:(?P<name>[a-z-]+) -->.*?<!-- /generated:(?P=name) -->", re.S)


def sync(document: str, blocks: Mapping[str, str]) -> str:
    """Replace each generated block in ``document``; every block must be present."""
    seen: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        name = match.group("name")
        if name not in blocks:
            raise KeyError(f"no renderer for generated block {name!r}")
        seen.add(name)
        return f"<!-- generated:{name} -->\n{blocks[name]}\n<!-- /generated:{name} -->"

    result = _BLOCK.sub(replace, document)
    missing = set(blocks) - seen
    if missing:
        raise KeyError(f"the document has no block for {sorted(missing)}")
    return result


def blocks(profile_data: Mapping[str, Any]) -> dict[str, str]:
    return {
        "columns": render_columns(),
        "population": render_population(profile_data),
        "evidence": render_evidence(profile_data),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Profile the data and update the leakage audit")
    parser.add_argument("--data", type=Path, default=None)
    parser.add_argument("--reports", type=Path, default=None)
    parser.add_argument("--check", action="store_true", help="only check the document is current")
    args = parser.parse_args(argv)
    reports: Path = args.reports or paths.reports_dir()
    document_path = reports / DOCUMENT
    profile_path = reports / PROFILE

    if args.check:
        profile_data = json.loads(profile_path.read_text(encoding="utf-8"))
        current = document_path.read_text(encoding="utf-8")
        if sync(current, blocks(profile_data)) != current:
            print(
                f"{document_path} is out of date: run python -m driftline.ml.audit", file=sys.stderr
            )
            return 1
        print(f"{document_path.name} matches the registry and {profile_path.name}")
        return 0

    directory: Path = args.data or paths.raw_dir()
    profile_data = profile(load_raw(directory), directory)
    profile_path.write_text(
        json.dumps(profile_data, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    document_path.write_text(
        sync(document_path.read_text(encoding="utf-8"), blocks(profile_data)),
        encoding="utf-8",
        newline="\n",
    )
    print(f"wrote {profile_path} and updated {document_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
