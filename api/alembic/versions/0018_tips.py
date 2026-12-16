"""Creator tips table.

Revision ID: 0018_tips
Revises: 0017_recon_break_quieted
Create Date: 2026-12-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_tips"
down_revision: str | None = "0017_recon_break_quieted"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tips",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("fan_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("creator_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("post_id", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("topup_amount_cents", sa.BigInteger(), nullable=True),
        sa.Column("phone_e164", sa.String(length=16), nullable=True),
        sa.Column("provider", sa.String(length=40), nullable=True),
        sa.Column("topup_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("transfer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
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
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "amount_cents > 0 AND amount_cents % 100 = 0",
            name="ck_tips_whole_shillings",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'failed')",
            name="ck_tips_status",
        ),
        sa.CheckConstraint(
            "source IN ('wallet', 'mpesa')",
            name="ck_tips_source",
        ),
        sa.CheckConstraint("fan_user_id <> creator_user_id", name="ck_tips_not_self"),
        sa.CheckConstraint(
            "(status = 'confirmed') = (transfer_id IS NOT NULL)",
            name="ck_tips_confirmed_has_transfer",
        ),
        sa.CheckConstraint(
            "source = 'mpesa' OR topup_id IS NULL",
            name="ck_tips_mpesa_has_topup",
        ),
        sa.CheckConstraint("char_length(request_hash) = 64", name="ck_tips_hash_len"),
        sa.ForeignKeyConstraint(
            ["fan_user_id"],
            ["users.id"],
            name="fk_tips_fan_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["creator_user_id"],
            ["users.id"],
            name="fk_tips_creator_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["topup_id"],
            ["topups.id"],
            name="fk_tips_topup_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_id"],
            ["transfers.id"],
            name="fk_tips_transfer_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("fan_user_id", "idempotency_key", name="uq_tips_fan_idempotency_key"),
        sa.UniqueConstraint("transfer_id", name="uq_tips_transfer_id"),
        sa.UniqueConstraint("topup_id", name="uq_tips_topup_id"),
        comment=(
            "Creator tips funded from wallet balance or M-PESA STK Push; "
            "confirmed tips point to one P2P transfer."
        ),
    )
    op.create_index("ix_tips_creator_status", "tips", ["creator_user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_tips_creator_status", table_name="tips")
    op.drop_table("tips")
