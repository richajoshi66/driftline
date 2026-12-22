"""The label, when it becomes known, and which orders are scored at each moment.

The label
---------
An order is **late** unless it was delivered on or before its promised date
(compared by calendar day). An order that was never recorded as delivered is
late too: the customer did not have it by the promised date.

When the label is known
-----------------------
For every order, at the end of the promised day: by then it has either
arrived (on time) or not (late). This is ``label_known_at``.

Using the delivery time instead would be wrong in a subtle way. On-time orders
would become known early, at delivery, and late ones only after the promise, so
any training set or "recent late rate" cut at a date would under-count recent
late orders. One rule for every order removes that bias.

The population
--------------
Each exclusion is counted under the first rule that removes it, so the audit
can report the funnel. See ``ml/reports/leakage-audit.md`` for the evidence
behind each date.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from driftline.ml.schema import (
    DELIVERED,
    HANDED_TO_CARRIER,
    PROMISED,
    PURCHASED,
    Moment,
)

FIRST_PURCHASE = pd.Timestamp("2017-01-01")
"""Before 2017 the data has a few hundred orders in total; too sparse to learn from."""

LAST_PROMISE = pd.Timestamp("2018-08-31")
"""The export stops recording late deliveries for later promises (0 of 1,948 promised in
September 2018 are late), so outcomes after this date are not trusted."""

ENDED_WITHOUT_DELIVERY = frozenset({"canceled", "unavailable"})
"""Orders that ended without a delivery attempt: a different outcome, not a late parcel."""

Outcome = str  # "on_time" | "late" | "not_delivered"


def labels(orders: pd.DataFrame) -> pd.DataFrame:
    """One row per order, indexed by ``order_id``.

    ``outcome`` and ``late`` as described above; ``label_known_at``, the end of the
    promised day; and ``labelled``, false for orders that ended without a delivery
    attempt or whose delivery time is missing. Their "outcome" is not lateness, so it
    never enters training or any rate computed from other orders' outcomes.
    """
    delivered = orders[DELIVERED]
    promised = orders[PROMISED]
    status = orders["order_status"]
    on_time = delivered.notna() & (delivered.dt.normalize() <= promised)
    outcome = pd.Series("late", index=orders.index, dtype="str")
    outcome = outcome.mask(on_time, "on_time").mask(delivered.isna(), "not_delivered")
    labelled = ~status.isin(ENDED_WITHOUT_DELIVERY) & ~((status == "delivered") & delivered.isna())
    return pd.DataFrame(
        {
            "outcome": outcome.to_numpy(),
            "late": (~on_time).to_numpy(),
            "label_known_at": (promised + pd.Timedelta(days=1)).to_numpy(),
            "labelled": labelled.to_numpy(),
        },
        index=pd.Index(orders["order_id"], name="order_id"),
    )


def moment_time(orders: pd.DataFrame, moment: Moment) -> pd.Series:
    """When each order reaches ``moment`` (NaT if it never does)."""
    column = PURCHASED if moment == "ordered" else HANDED_TO_CARRIER
    return orders[column]


Rule = tuple[str, Callable[[pd.DataFrame], pd.Series]]

_COMMON_RULES: tuple[Rule, ...] = (
    ("purchased before 2017", lambda o: o[PURCHASED] < FIRST_PURCHASE),
    ("promised after 2018-08-31 (outcome not observed)", lambda o: o[PROMISED] > LAST_PROMISE),
    (
        "canceled or unavailable (no delivery attempt)",
        lambda o: o["order_status"].isin(ENDED_WITHOUT_DELIVERY),
    ),
    (
        "marked delivered without a delivery time",
        lambda o: (o["order_status"] == "delivered") & o[DELIVERED].isna(),
    ),
)

_HANDOVER_RULES: tuple[Rule, ...] = (
    ("never handed to the carrier", lambda o: o[HANDED_TO_CARRIER].isna()),
    ("handover recorded before purchase", lambda o: o[HANDED_TO_CARRIER] < o[PURCHASED]),
    ("delivery recorded before handover", lambda o: o[DELIVERED] <= o[HANDED_TO_CARRIER]),
    (
        "handed over after the promised day (already late: a rule, not the model)",
        lambda o: o[HANDED_TO_CARRIER] >= o[PROMISED] + pd.Timedelta(days=1),
    ),
)


@dataclass(frozen=True)
class Population:
    moment: Moment
    order_ids: pd.Index
    exclusions: dict[str, int]
    total: int


def population(orders: pd.DataFrame, moment: Moment) -> Population:
    """The orders scored at ``moment``, and how many each rule removed."""
    rules = _COMMON_RULES + (_HANDOVER_RULES if moment == "handed_to_carrier" else ())
    remaining = pd.Series(True, index=orders.index)
    exclusions: dict[str, int] = {}
    for reason, rule in rules:
        hit = remaining & rule(orders).fillna(False).astype(bool)
        exclusions[reason] = int(hit.sum())
        remaining &= ~hit
    return Population(
        moment=moment,
        order_ids=pd.Index(orders.loc[remaining, "order_id"], name="order_id"),
        exclusions=exclusions,
        total=len(orders),
    )
