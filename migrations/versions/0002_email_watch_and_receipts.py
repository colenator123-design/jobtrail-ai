"""email watch and receipts

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22 19:18:04.817676
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = "kind IN ('created', 'status', 'note', 'followup')"
NEW_KINDS = "kind IN ('created', 'status', 'note', 'followup', 'email')"


def upgrade() -> None:
    op.create_table(
        "email_watch",
        sa.Column("domain", sa.String(length=120), nullable=False),
        sa.Column("company_keyword", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("domain", name=op.f("pk_email_watch")),
    )
    op.create_table(
        "email_receipts",
        sa.Column("id_hash", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("from_domain", sa.String(length=120), nullable=False),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_email_receipts_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id_hash", name=op.f("pk_email_receipts")),
    )
    # alembic autogenerate does not see CHECK constraint changes: done by hand.
    op.drop_constraint(op.f("ck_job_events_kind_valid"), "job_events", type_="check")
    op.create_check_constraint(op.f("ck_job_events_kind_valid"), "job_events", NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM job_events WHERE kind = 'email'")
    op.drop_constraint(op.f("ck_job_events_kind_valid"), "job_events", type_="check")
    op.create_check_constraint(op.f("ck_job_events_kind_valid"), "job_events", OLD_KINDS)
    op.drop_table("email_receipts")
    op.drop_table("email_watch")
