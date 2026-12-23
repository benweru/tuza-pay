"""STK top-ups and every callback received for them."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xmoney.db import Base


class TopupStatus(StrEnum):
    INITIATED = "initiated"
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    EXPIRED = "expired"


class CallbackDisposition(StrEnum):
    APPLIED = "applied"
    RECORDED = "recorded"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"
    AMOUNT_MISMATCH = "amount_mismatch"
    UNMATCHED = "unmatched"


class Topup(Base):
    __tablename__ = "topups"
    __table_args__ = (
        CheckConstraint(
            "amount_cents > 0 AND amount_cents % 100 = 0", name="ck_topups_whole_shillings"
        ),
        CheckConstraint(
            "status IN ('initiated', 'pending', 'succeeded', 'failed', 'expired')",
            name="ck_topups_status",
        ),
        CheckConstraint(
            "(status = 'succeeded') = (journal_entry_id IS NOT NULL)",
            name="ck_topups_succeeded_has_entry",
        ),
        CheckConstraint(
            "status = 'initiated' OR status = 'failed' OR status = 'expired' "
            "OR checkout_request_id IS NOT NULL",
            name="ck_topups_pending_has_checkout",
        ),
        CheckConstraint("char_length(request_hash) = 64", name="ck_topups_hash_len"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_topups_user_idempotency_key"),
        UniqueConstraint("checkout_request_id", name="uq_topups_checkout_request_id"),
        UniqueConstraint("mpesa_receipt_number", name="uq_topups_mpesa_receipt_number"),
        UniqueConstraint("journal_entry_id", name="uq_topups_journal_entry_id"),
        Index("ix_topups_status_created", "status", "created_at"),
        {"comment": "STK Push top-ups: initiated -> pending -> succeeded | failed | expired."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.id", name="fk_topups_user_id", ondelete="RESTRICT"), nullable=False
    )
    wallet_account_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("ledger_accounts.id", name="fk_topups_wallet_account_id", ondelete="RESTRICT"),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    phone_e164: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    merchant_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkout_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_desc: Mapped[str | None] = mapped_column(String(300), nullable=True)
    mpesa_receipt_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    journal_entry_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("journal_entries.id", name="fk_topups_journal_entry_id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StkCallbackLog(Base):
    __tablename__ = "stk_callbacks"
    __table_args__ = (
        CheckConstraint(
            "disposition IN ("
            "'applied', 'duplicate', 'conflict', 'amount_mismatch', 'unmatched', 'recorded')",
            name="ck_stk_callbacks_disposition",
        ),
        Index("ix_stk_callbacks_checkout_request_id", "checkout_request_id"),
        {"comment": "Every STK callback as received, and what it did. Duplicates are kept."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    checkout_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    topup_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("topups.id", name="fk_stk_callbacks_topup_id", ondelete="RESTRICT"),
        nullable=True,
    )
    result_code: Mapped[int] = mapped_column(Integer, nullable=False)
    disposition: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CashoutStatus(StrEnum):
    INITIATED = "initiated"
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    EXPIRED = "expired"


class Cashout(Base):
    __tablename__ = "cashouts"
    __table_args__ = (
        CheckConstraint(
            "amount_cents > 0 AND amount_cents % 100 = 0", name="ck_cashouts_whole_shillings"
        ),
        CheckConstraint(
            "status IN ('initiated', 'pending', 'succeeded', 'failed', 'expired')",
            name="ck_cashouts_status",
        ),
        CheckConstraint(
            "(status = 'succeeded') = (settle_journal_entry_id IS NOT NULL)",
            name="ck_cashouts_succeeded_has_settle",
        ),
        CheckConstraint(
            "(status = 'failed') = (release_journal_entry_id IS NOT NULL)",
            name="ck_cashouts_failed_has_release",
        ),
        CheckConstraint(
            "status IN ('initiated', 'failed') OR conversation_id IS NOT NULL",
            name="ck_cashouts_pending_has_conversation",
        ),
        CheckConstraint("char_length(request_hash) = 64", name="ck_cashouts_hash_len"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_cashouts_user_idempotency_key"),
        UniqueConstraint(
            "originator_conversation_id", name="uq_cashouts_originator_conversation_id"
        ),
        UniqueConstraint("conversation_id", name="uq_cashouts_conversation_id"),
        UniqueConstraint("mpesa_receipt_number", name="uq_cashouts_mpesa_receipt_number"),
        UniqueConstraint("hold_journal_entry_id", name="uq_cashouts_hold_journal_entry_id"),
        UniqueConstraint("settle_journal_entry_id", name="uq_cashouts_settle_journal_entry_id"),
        UniqueConstraint("release_journal_entry_id", name="uq_cashouts_release_journal_entry_id"),
        Index("ix_cashouts_status_created", "status", "created_at"),
        {"comment": ("B2C cash-outs: hold the wallet, then settle or release on the rail result.")},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_cashouts_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    wallet_account_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("ledger_accounts.id", name="fk_cashouts_wallet_account_id", ondelete="RESTRICT"),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    phone_e164: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    originator_conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_desc: Mapped[str | None] = mapped_column(String(300), nullable=True)
    mpesa_receipt_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    hold_journal_entry_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "journal_entries.id", name="fk_cashouts_hold_journal_entry_id", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    settle_journal_entry_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "journal_entries.id", name="fk_cashouts_settle_journal_entry_id", ondelete="RESTRICT"
        ),
        nullable=True,
    )
    release_journal_entry_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "journal_entries.id", name="fk_cashouts_release_journal_entry_id", ondelete="RESTRICT"
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class B2cCallbackLog(Base):
    __tablename__ = "b2c_callbacks"
    __table_args__ = (
        CheckConstraint(
            "disposition IN ("
            "'applied', 'duplicate', 'conflict', 'amount_mismatch', 'unmatched', 'recorded')",
            name="ck_b2c_callbacks_disposition",
        ),
        Index("ix_b2c_callbacks_originator_conversation_id", "originator_conversation_id"),
        {
            "comment": (
                "Every B2C result or timeout callback, and what it did. Duplicates are kept."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    originator_conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cashout_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("cashouts.id", name="fk_b2c_callbacks_cashout_id", ondelete="RESTRICT"),
        nullable=True,
    )
    result_code: Mapped[int] = mapped_column(Integer, nullable=False)
    timed_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    disposition: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MockPayment(Base):
    """What the mock says it was paid. M-PESA's record, never read by the ledger or top-ups."""

    __tablename__ = "daraja_mock_payments"
    __table_args__ = (
        CheckConstraint("amount_shillings > 0", name="ck_daraja_mock_payments_amount"),
        UniqueConstraint("idempotency_key", name="uq_daraja_mock_payments_idempotency_key"),
        UniqueConstraint("receipt", name="uq_daraja_mock_payments_receipt"),
        {"comment": "Simulated M-PESA payments, kept by the Daraja mock. Not part of the ledger."},
    )

    checkout_request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    merchant_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    phone: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_shillings: Mapped[int] = mapped_column(Integer, nullable=False)
    callback_url: Mapped[str] = mapped_column(String(500), nullable=False)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    receipt: Mapped[str | None] = mapped_column(String(40), nullable=True)
    drop_callback: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
