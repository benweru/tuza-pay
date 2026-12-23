"""Keep the Daraja mock's STK payments in Postgres so they survive a restart.

Revision ID: 0021_daraja_mock_payments
Revises: 0020_tip_payouts
Create Date: 2026-12-23

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_daraja_mock_payments"
down_revision: str | None = "0020_tip_payouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "daraja_mock_payments",
        sa.Column("checkout_request_id", sa.String(length=64), primary_key=True),
        sa.Column("merchant_request_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("phone", sa.String(length=16), nullable=False),
        sa.Column("amount_shillings", sa.Integer(), nullable=False),
        sa.Column("callback_url", sa.String(length=500), nullable=False),
        sa.Column("outcome", sa.String(length=40), nullable=False),
        sa.Column("receipt", sa.String(length=40), nullable=True),
        sa.Column("drop_callback", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completes_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_shillings > 0", name="ck_daraja_mock_payments_amount"),
        sa.UniqueConstraint("idempotency_key", name="uq_daraja_mock_payments_idempotency_key"),
        sa.UniqueConstraint("receipt", name="uq_daraja_mock_payments_receipt"),
        comment="Simulated M-PESA payments, kept by the Daraja mock. Not part of the ledger.",
    )


def downgrade() -> None:
    op.drop_table("daraja_mock_payments")
