"""Creator payout settings and per-tip payout tables."""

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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from xmoney.db import Base


class PayoutMode(StrEnum):
    MANUAL = "manual"
    INSTANT = "instant"
    BATCH = "batch"


class TipPayoutStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CreatorPayoutSettings(Base):
    __tablename__ = "creator_payout_settings"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('manual', 'instant', 'batch')",
            name="ck_creator_payout_settings_mode",
        ),
        {
            "comment": (
                "Per-creator automatic payout preference (manual, instant, or batch) "
                "for settled tips."
            )
        },
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_creator_payout_settings_user_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'manual'"))
    phone_e164: Mapped[str | None] = mapped_column(String(16), nullable=True)
    auto_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TipPayout(Base):
    __tablename__ = "tip_payouts"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('instant', 'batch')",
            name="ck_tip_payouts_mode",
        ),
        CheckConstraint(
            "status IN ('queued', 'sent', 'failed', 'cancelled')",
            name="ck_tip_payouts_status",
        ),
        CheckConstraint(
            "amount_cents > 0 AND amount_cents % 100 = 0",
            name="ck_tip_payouts_whole_shillings",
        ),
        CheckConstraint(
            "(status = 'sent') = (cashout_id IS NOT NULL)",
            name="ck_tip_payouts_sent_has_cashout",
        ),
        UniqueConstraint("tip_id", name="uq_tip_payouts_tip_id"),
        Index("ix_tip_payouts_creator_status", "creator_user_id", "status"),
        Index("ix_tip_payouts_status_mode_group", "status", "mode", "group_id"),
        {"comment": "Per-tip automatic creator payouts dispatched through B2C cash-outs."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tip_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("tips.id", name="fk_tip_payouts_tip_id", ondelete="RESTRICT"),
        nullable=False,
    )
    creator_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_tip_payouts_creator_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    phone_e164: Mapped[str] = mapped_column(String(16), nullable=False)
    group_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    cashout_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("cashouts.id", name="fk_tip_payouts_cashout_id", ondelete="RESTRICT"),
        nullable=True,
    )
    failure_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
