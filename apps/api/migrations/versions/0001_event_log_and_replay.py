"""The event log, the risk scores, the outbox and the replay's script and clock.

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox")),
    )
    op.create_index(op.f("ix_outbox_epoch"), "outbox", ["epoch"], unique=False)
    op.create_table(
        "replay_orders",
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("purchased_at", sa.DateTime(), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("handed_at", sa.DateTime(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("promised_end", sa.DateTime(), nullable=False),
        sa.Column("customer_state", sa.String(length=8), nullable=False),
        sa.Column("seller_state", sa.String(length=8), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("total_price", sa.Float(), nullable=True),
        sa.Column("features_ordered", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("features_handed", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("order_id", name=op.f("pk_replay_orders")),
    )
    op.create_index(
        op.f("ix_replay_orders_purchased_at"), "replay_orders", ["purchased_at"], unique=False
    )
    op.create_table(
        "shipments",
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("purchased_at", sa.DateTime(), nullable=False),
        sa.Column("promised_end", sa.DateTime(), nullable=False),
        sa.Column("customer_state", sa.String(length=8), nullable=False),
        sa.Column("seller_state", sa.String(length=8), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("total_price", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("late_by_rule", sa.Boolean(), nullable=False),
        sa.Column("promise_passed", sa.Boolean(), nullable=False),
        sa.Column("p_late", sa.Float(), nullable=True),
        sa.Column("moment", sa.String(length=32), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("scored_at", sa.DateTime(), nullable=True),
        sa.Column("top_factors", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "status IN ('ordered', 'approved', 'handed_to_carrier', 'delivered')",
            name=op.f("ck_shipments_status"),
        ),
        sa.CheckConstraint(
            "p_late IS NULL OR p_late BETWEEN 0 AND 1", name=op.f("ck_shipments_p_late")
        ),
        sa.PrimaryKeyConstraint("epoch", "order_id", name=op.f("pk_shipments")),
    )
    op.create_index("ix_shipments_queue", "shipments", ["epoch", "p_late"], unique=False)
    op.create_table(
        "sim_clock",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("window_start", sa.Date(), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("speed", sa.Float(), nullable=False),
        sa.Column("wall_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("position", sa.DateTime(), nullable=False),
        sa.Column("last_tick_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_sim_clock_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sim_clock")),
    )
    op.create_table(
        "risk_scores",
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("event_seq", sa.Integer(), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("moment", sa.String(length=32), nullable=False),
        sa.Column("p_late", sa.Float(), nullable=False),
        sa.Column("top_factors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scored_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("p_late BETWEEN 0 AND 1", name=op.f("ck_risk_scores_p_late")),
        sa.ForeignKeyConstraint(
            ["epoch", "order_id"],
            ["shipments.epoch", "shipments.order_id"],
            name=op.f("fk_risk_scores_epoch_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "epoch", "order_id", "event_seq", "model_version", name=op.f("pk_risk_scores")
        ),
    )
    op.create_table(
        "shipment_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "kind IN ('ordered', 'approved', 'handed_to_carrier', 'exception', 'delivered')",
            name=op.f("ck_shipment_events_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["epoch", "order_id"],
            ["shipments.epoch", "shipments.order_id"],
            name=op.f("fk_shipment_events_epoch_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_events")),
        sa.UniqueConstraint("epoch", "order_id", "seq", name="uq_shipment_events_order_seq"),
    )


def downgrade() -> None:
    op.drop_table("shipment_events")
    op.drop_table("risk_scores")
    op.drop_table("sim_clock")
    op.drop_index("ix_shipments_queue", table_name="shipments")
    op.drop_table("shipments")
    op.drop_index(op.f("ix_replay_orders_purchased_at"), table_name="replay_orders")
    op.drop_table("replay_orders")
    op.drop_index(op.f("ix_outbox_epoch"), table_name="outbox")
    op.drop_table("outbox")
