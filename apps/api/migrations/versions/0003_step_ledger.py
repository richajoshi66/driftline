"""The cost ledger on each step: prompt version, replayed or not, and the trace id.

``replayed`` separates model calls answered from a recording (free) from calls a
provider answered, which the daily model-call budget counts. The index serves
that count, which looks back 24 hours of wall time.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("case_steps", sa.Column("prompt_version", sa.String(length=32), nullable=True))
    op.add_column("case_steps", sa.Column("replayed", sa.Boolean(), nullable=True))
    op.add_column("case_steps", sa.Column("trace_id", sa.String(length=32), nullable=True))
    op.create_index("ix_case_steps_kind_started_at", "case_steps", ["kind", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_case_steps_kind_started_at", table_name="case_steps")
    op.drop_column("case_steps", "trace_id")
    op.drop_column("case_steps", "replayed")
    op.drop_column("case_steps", "prompt_version")
