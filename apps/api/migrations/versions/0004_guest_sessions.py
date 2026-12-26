"""Guest sessions: who decided, and the live runs each visitor started.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("decisions", sa.Column("visitor_id", sa.String(length=32), nullable=True))
    op.create_table(
        "guest_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("visitor_id", sa.String(length=32), nullable=False),
        sa.Column("case_id", sa.String(length=36), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_guest_runs_case_id_cases"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_guest_runs")),
    )
    op.create_index("ix_guest_runs_visitor_started_at", "guest_runs", ["visitor_id", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_guest_runs_visitor_started_at", table_name="guest_runs")
    op.drop_table("guest_runs")
    op.drop_column("decisions", "visitor_id")
