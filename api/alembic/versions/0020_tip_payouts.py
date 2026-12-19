"""Creator automatic payout settings and per-tip payout records.

Revision ID: 0020_tip_payouts
Revises: 0019_staff_audit_append_only
Create Date: 2026-12-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020_tip_payouts"
down_revision: str | None = "0019_staff_audit_append_only"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "creator_payout_settings",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "mode",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'manual'"),
        ),
        sa.Column("phone_e164", sa.String(length=16), nullable=True),
        sa.Column("auto_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "mode IN ('manual', 'instant', 'batch')",
            name="ck_creator_payout_settings_mode",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_creator_payout_settings_user_id",
            ondelete="RESTRICT",
        ),
        comment=(
            "Per-creator automatic payout preference (manual, instant, or batch) for settled tips."
        ),
    )

    op.create_table(
        "tip_payouts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tip_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("creator_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("phone_e164", sa.String(length=16), nullable=False),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cashout_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("failure_reason", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "mode IN ('instant', 'batch')",
            name="ck_tip_payouts_mode",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'sent', 'failed', 'cancelled')",
            name="ck_tip_payouts_status",
        ),
        sa.CheckConstraint(
            "amount_cents > 0 AND amount_cents % 100 = 0",
            name="ck_tip_payouts_whole_shillings",
        ),
        sa.CheckConstraint(
            "(status = 'sent') = (cashout_id IS NOT NULL)",
            name="ck_tip_payouts_sent_has_cashout",
        ),
        sa.ForeignKeyConstraint(
            ["tip_id"],
            ["tips.id"],
            name="fk_tip_payouts_tip_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["creator_user_id"],
            ["users.id"],
            name="fk_tip_payouts_creator_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["cashout_id"],
            ["cashouts.id"],
            name="fk_tip_payouts_cashout_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tip_id", name="uq_tip_payouts_tip_id"),
        comment="Per-tip automatic creator payouts dispatched through B2C cash-outs.",
    )
    op.create_index("ix_tip_payouts_creator_status", "tip_payouts", ["creator_user_id", "status"])
    op.create_index(
        "ix_tip_payouts_status_mode_group",
        "tip_payouts",
        ["status", "mode", "group_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_tip_payouts_status_mode_group", table_name="tip_payouts")
    op.drop_index("ix_tip_payouts_creator_status", table_name="tip_payouts")
    op.drop_table("tip_payouts")
    op.drop_table("creator_payout_settings")
