from datetime import datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.events.tables import Shipment
from driftline.features.shipments.service import queue

WHEN = datetime(2018, 5, 3, 12)

# (order_id, late_by_rule, p_late), in the order the queue must give them.
EXPECTED = [
    ("r1", True, 0.4),
    ("r2", True, None),
    ("a", False, 0.9),
    ("b", False, 0.5),
    ("c", False, 0.5),
    ("d", False, 0.1),
    ("e", False, None),
    ("f", False, None),
]


@pytest.mark.parametrize("limit", [1, 2, 3, 8])
async def test_pages_follow_rule_then_risk_with_unscored_last(
    session: AsyncSession, limit: int
) -> None:
    for order_id, rule, p in reversed(EXPECTED):
        session.add(
            Shipment(
                epoch=1,
                order_id=order_id,
                purchased_at=WHEN,
                promised_end=WHEN,
                customer_state="SP",
                seller_state="SP",
                category="toys",
                total_price=10.0,
                status="ordered",
                updated_at=WHEN,
                late_by_rule=rule,
                p_late=p,
            )
        )
    session.add(
        Shipment(
            epoch=1,
            order_id="done",
            purchased_at=WHEN,
            promised_end=WHEN,
            customer_state="SP",
            seller_state="SP",
            category="toys",
            total_price=10.0,
            status="delivered",
            updated_at=WHEN,
            p_late=0.99,
        )
    )
    await session.commit()

    seen: list[str] = []
    cursor = None
    while True:
        page = await queue(session, 1, None, limit, cursor)
        assert page.total == len(EXPECTED)
        seen += [s.order_id for s in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break

    assert seen == [order_id for order_id, _, _ in EXPECTED]
