"""Creator tips table. Each confirmed tip points to a single P2P transfer."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from xmoney.db import Base


class TipStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    FAILED = "failed"


class TipSource(StrEnum):
    WALLET = "wallet"
    MPESA = "mpesa"


class Tip(Base):
    __tablename__ = "tips"
    __table_args__ = (
        CheckConstraint(
            "amount_cents > 0 AND amount_cents % 100 = 0",
            name="ck_tips_whole_shillings",
        ),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'failed')",
            name="ck_tips_status",
        ),
        CheckConstraint(
            "source IN ('wallet', 'mpesa')",
            name="ck_tips_source",
        ),
        CheckConstraint("fan_user_id <> creator_user_id", name="ck_tips_not_self"),
        CheckConstraint(
            "(status = 'confirmed') = (transfer_id IS NOT NULL)",
            name="ck_tips_confirmed_has_transfer",
        ),
        CheckConstraint(
            "source = 'mpesa' OR topup_id IS NULL",
            name="ck_tips_mpesa_has_topup",
        ),
        CheckConstraint("char_length(request_hash) = 64", name="ck_tips_hash_len"),
        CheckConstraint(
            "message IS NULL OR char_length(message) <= 140",
            name="ck_tips_message_len",
        ),
        UniqueConstraint("fan_user_id", "idempotency_key", name="uq_tips_fan_idempotency_key"),
        UniqueConstraint("transfer_id", name="uq_tips_transfer_id"),
        UniqueConstraint("topup_id", name="uq_tips_topup_id"),
        Index("ix_tips_creator_status", "creator_user_id", "status"),
        {
            "comment": (
                "Creator tips funded from wallet balance or M-PESA STK Push; "
                "confirmed tips point to one P2P transfer."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    fan_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_tips_fan_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    creator_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_tips_creator_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    post_id: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    topup_amount_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    phone_e164: Mapped[str | None] = mapped_column(String(16), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    topup_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("topups.id", name="fk_tips_topup_id", ondelete="RESTRICT"),
        nullable=True,
    )
    transfer_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("transfers.id", name="fk_tips_transfer_id", ondelete="RESTRICT"),
        nullable=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str | None] = mapped_column(String(140), nullable=True)
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
