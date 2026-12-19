"""Outbox handler for automatic creator tip payouts (`tip.payout`).

Loads the payout group (`group_id = lead.id`), calls `payments.cashouts.start_cashout`
with deterministic `idempotency_key = tip-payout:{lead.id}` outside any tip-confirm
transaction, and records `cashout_id` + `status = 'sent'` on every row in the group.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from xmoney.db import get_sessionmaker, import_mapped_tables, release_read_transaction
from xmoney.errors import (
    IdempotencyConflict,
    InsufficientFunds,
    InvalidAmount,
    RailUnavailable,
)
from xmoney.ledger.models import LedgerAccount
from xmoney.outbox.service import Claim, PermanentFailure
from xmoney.payments.cashouts import start_cashout
from xmoney.payments.deps import Rails, build_rails
from xmoney.payments.provider import PaymentsProvider
from xmoney.payouts.models import TipPayout, TipPayoutStatus
from xmoney.payouts.service import TIP_PAYOUT

__all__ = ["TIP_PAYOUT", "dispatch_tip_payout", "handle_tip_payout"]


def handle_tip_payout(claim: Claim) -> None:
    import_mapped_tables()
    rails = build_rails()
    try:
        with get_sessionmaker()() as session:
            dispatch_tip_payout(session, rails, claim)
    finally:
        rails.close()


def dispatch_tip_payout(
    session: Session,
    rail: PaymentsProvider | Rails,
    claim: Claim,
    now: datetime | None = None,
) -> None:
    """Submit one claimed tip payout group as a B2C cash-out. Idempotent on retry."""
    ts = now or datetime.now(UTC)
    try:
        lead_id = UUID(str(claim.payload["payout_id"]))
    except (KeyError, ValueError) as exc:
        raise PermanentFailure(f"{TIP_PAYOUT} payload is not a payout id: {claim.payload}") from exc

    lead = session.get(TipPayout, lead_id, populate_existing=True)
    if lead is None:
        raise PermanentFailure(f"tip payout {lead_id} is gone")

    group = list(
        session.scalars(
            select(TipPayout)
            .where(TipPayout.group_id == lead.id)
            .order_by(TipPayout.created_at, TipPayout.id)
        ).all()
    )
    if not group:
        group = [lead]

    queued = [row for row in group if TipPayoutStatus(row.status) is TipPayoutStatus.QUEUED]
    if not queued:
        return

    group_ids = [row.id for row in queued]
    total_amount_cents = sum(row.amount_cents for row in queued)
    phone_e164 = lead.phone_e164
    creator_user_id = lead.creator_user_id

    wallet = session.scalar(
        select(LedgerAccount).where(LedgerAccount.owner_user_id == creator_user_id)
    )
    if wallet is None:
        reason = "creator wallet account not found"
        _record_group_failure(session, group_ids, reason, ts)
        raise PermanentFailure(reason)

    try:
        provider = _provider_for(rail, phone_e164)
    except RailUnavailable as exc:
        _record_group_failure(session, group_ids, str(exc), ts)
        raise PermanentFailure(str(exc)) from exc

    try:
        cashout_view = start_cashout(
            session,
            provider,
            user_id=creator_user_id,
            wallet_account_id=wallet.id,
            phone=phone_e164,
            amount_cents=total_amount_cents,
            idempotency_key=f"tip-payout:{lead.id}",
            now=ts,
        )
    except (InvalidAmount, RailUnavailable, IdempotencyConflict) as exc:
        _record_group_failure(session, group_ids, str(exc), ts)
        raise PermanentFailure(str(exc)) from exc
    except InsufficientFunds as exc:
        if claim.attempt >= claim.max_attempts:
            _record_group_failure(session, group_ids, str(exc), ts)
            raise PermanentFailure(str(exc)) from exc
        raise
    except Exception as exc:
        if claim.attempt >= claim.max_attempts:
            _record_group_failure(session, group_ids, str(exc), ts)
        raise

    _record_group_sent(session, group_ids, cashout_view.id, ts)


def _provider_for(rail: PaymentsProvider | Rails, phone_e164: str) -> PaymentsProvider:
    if isinstance(rail, Rails):
        return rail.for_new_topup(None, phone_e164)
    return rail


def _record_group_sent(
    session: Session,
    payout_ids: list[UUID],
    cashout_id: UUID,
    now: datetime,
) -> None:
    release_read_transaction(session)
    with session.begin():
        rows = session.scalars(
            select(TipPayout)
            .where(TipPayout.id.in_(payout_ids))
            .order_by(TipPayout.id)
            .with_for_update()
        ).all()
        for row in rows:
            if TipPayoutStatus(row.status) is TipPayoutStatus.QUEUED:
                row.status = TipPayoutStatus.SENT.value
                row.cashout_id = cashout_id
                row.failure_reason = None
                row.updated_at = now


def _record_group_failure(
    session: Session,
    payout_ids: list[UUID],
    reason: str,
    now: datetime,
) -> None:
    release_read_transaction(session)
    with session.begin():
        rows = session.scalars(
            select(TipPayout)
            .where(TipPayout.id.in_(payout_ids))
            .order_by(TipPayout.id)
            .with_for_update()
        ).all()
        for row in rows:
            if TipPayoutStatus(row.status) is TipPayoutStatus.QUEUED:
                row.status = TipPayoutStatus.FAILED.value
                row.failure_reason = reason[:300]
                row.updated_at = now
