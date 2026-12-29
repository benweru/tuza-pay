"""Creator tip orchestration. Reuses transfers.service.send and payments.topups."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from xmoney.db import release_read_transaction
from xmoney.errors import (
    IdempotencyConflict,
    InsufficientFunds,
    InvalidTip,
    TipNotFound,
)
from xmoney.identity.models import User
from xmoney.identity.service import lookup_handle
from xmoney.identity.validators import normalize_phone
from xmoney.ledger.models import LedgerAccount
from xmoney.ledger.money import require_cents, require_idempotency_key
from xmoney.payments.deps import Rails
from xmoney.payments.models import Cashout, Topup, TopupStatus
from xmoney.payments.topups import resolve_topup, start_topup
from xmoney.payouts.models import TipPayout
from xmoney.payouts.service import effective_status, enqueue_tip_payout_in_txn
from xmoney.tips.feed import get_post
from xmoney.tips.models import Tip, TipSource, TipStatus
from xmoney.transfers.fees import quote_p2p
from xmoney.transfers.models import Transfer
from xmoney.transfers.service import send

TIP_NS = UUID("8b8e5e66-1f0d-4f6a-8c5f-6b19a2a8c2e1")
_UNIQUE_VIOLATION = "23505"


@dataclass(frozen=True)
class TipView:
    id: UUID
    status: TipStatus
    source: TipSource
    post_id: str
    creator_handle: str
    fan_handle: str
    amount_cents: int
    fee_cents: int | None
    topup_id: UUID | None
    transfer_id: UUID | None
    failure_reason: str | None
    created_at: datetime
    confirmed_at: datetime | None
    idempotent_replay: bool


@dataclass(frozen=True)
class EarningLine:
    tip_id: UUID
    fan_handle: str
    post_id: str
    amount_cents: int
    confirmed_at: datetime
    payout_status: str | None = None


@dataclass(frozen=True)
class EarningsView:
    total_cents: int
    count: int
    recent: list[EarningLine]


def ceil_to_shilling(cents: int) -> int:
    """Round an integer cent amount up to the nearest whole shilling (100 cents)."""
    return ((cents + 99) // 100) * 100


def create_tip(
    session: Session,
    rails: Rails,
    *,
    fan_user_id: UUID,
    fan_handle: str,
    fan_wallet_id: UUID,
    fan_phone: str,
    post_id: str,
    amount_cents: int,
    source: TipSource,
    idempotency_key: str,
    phone: str | None = None,
    rail: str | None = None,
    message: str | None = None,
    now: datetime | None = None,
) -> TipView:
    """Start a wallet or M-PESA tip. Wallet tips confirm immediately; M-PESA tips settle on poll."""
    amount = _require_tip_amount(amount_cents)
    key = require_idempotency_key(idempotency_key)
    trimmed = _normalize_message(message)

    if source is TipSource.MPESA:
        normalized_phone = normalize_phone(phone or fan_phone)
        phone_e164: str | None = normalized_phone
        provider = rails.for_new_topup(rail, normalized_phone)
        rail_name: str | None = provider.name
    else:
        phone_e164 = normalize_phone(phone) if phone is not None else None
        provider = None
        rail_name = None

    digest = _request_hash(post_id, source, amount, rail_name, phone_e164, trimmed)
    existing = _find_existing(session, fan_user_id, key)
    if existing is not None:
        return _replay_or_conflict(session, existing, digest)

    post = get_post(session, post_id)
    creator = lookup_handle(session, post.creator_handle)
    if creator.user_id == fan_user_id:
        raise InvalidTip("you cannot tip yourself")

    tip_id = _tip_id(fan_user_id, key)
    ts = now or datetime.now(UTC)

    topup_cents: int | None = None
    if source is TipSource.MPESA:
        quote = quote_p2p(session, sender_user_id=fan_user_id, amount_cents=amount)
        topup_cents = ceil_to_shilling(quote.total_cents)

    tip = Tip(
        id=tip_id,
        fan_user_id=fan_user_id,
        creator_user_id=creator.user_id,
        post_id=post.id,
        source=source.value,
        status=TipStatus.PENDING.value,
        amount_cents=amount,
        topup_amount_cents=topup_cents,
        phone_e164=phone_e164,
        provider=rail_name,
        topup_id=None,
        transfer_id=None,
        idempotency_key=key,
        request_hash=digest,
        message=trimmed,
        hidden_at=None,
        failure_reason=None,
        updated_at=ts,
        confirmed_at=None,
    )
    saved = _insert_or_replay(session, tip, fan_user_id=fan_user_id, key=key, digest=digest)
    if saved is not None:
        return saved

    if source is TipSource.WALLET:
        try:
            transfer_view = send(
                session,
                sender_user_id=fan_user_id,
                sender_handle=fan_handle,
                sender_wallet_id=fan_wallet_id,
                to_handle=creator.handle,
                amount_cents=amount,
                idempotency_key=f"tip:{tip.id}",
                note=f"Tip on {post.id}",
            )
        except InsufficientFunds as exc:
            _fail_wallet_tip(session, tip.id, str(exc), ts)
            raise
        confirmed = _confirm_tip(session, tip.id, transfer_view.id, ts)
        return _tip_view(
            session,
            confirmed,
            replay=False,
            fan_handle=fan_handle,
            creator_handle=creator.handle,
            fee_cents=transfer_view.fee_cents,
        )

    assert provider is not None and phone_e164 is not None and topup_cents is not None
    topup_view = start_topup(
        session,
        provider,
        user_id=fan_user_id,
        wallet_account_id=fan_wallet_id,
        phone=phone_e164,
        amount_cents=topup_cents,
        idempotency_key=f"tip:{tip.id}:topup",
        now=ts,
    )
    linked = _attach_topup(session, tip.id, topup_view.id, ts)
    return _tip_view(
        session,
        linked,
        replay=False,
        fan_handle=fan_handle,
        creator_handle=creator.handle,
        fee_cents=None,
    )


def settle_tip(
    session: Session,
    rails: Rails,
    tip_id: UUID,
    now: datetime | None = None,
) -> Tip:
    """Resume a pending tip or settle a late-credited M-PESA tip via transfers.send at most once."""
    tip = session.get(Tip, tip_id, populate_existing=True)
    if tip is None:
        raise TipNotFound("no such tip")

    status = TipStatus(tip.status)
    source = TipSource(tip.source)
    ts = now or datetime.now(UTC)

    if status is TipStatus.CONFIRMED:
        return tip

    if source is TipSource.WALLET:
        if status is not TipStatus.PENDING:
            return tip
        return _settle_wallet_tip(session, tip, ts)

    if status is TipStatus.PENDING and tip.topup_id is None:
        tip = _ensure_mpesa_topup(session, rails, tip, ts)

    if tip.topup_id is None:
        return tip

    topup = session.get(Topup, tip.topup_id, populate_existing=True)
    if topup is None:
        return tip

    provider = rails.for_topup(topup.provider)
    resolved = resolve_topup(session, provider, topup.id, now=now)
    resolved_status = TopupStatus(resolved.status)

    if resolved_status is TopupStatus.SUCCEEDED or resolved.journal_entry_id is not None:
        return _settle_mpesa_transfer(session, tip, ts)

    if status is TipStatus.PENDING and resolved_status in (
        TopupStatus.FAILED,
        TopupStatus.EXPIRED,
    ):
        reason = resolved.result_desc or f"M-PESA top-up {resolved_status.value}"
        release_read_transaction(session)
        late_succeeded = False
        with session.begin():
            locked = session.scalar(select(Tip).where(Tip.id == tip_id).with_for_update())
            assert locked is not None
            if TipStatus(locked.status) is TipStatus.PENDING:
                fresh_topup = session.scalar(
                    select(Topup).where(Topup.id == topup.id).with_for_update()
                )
                if fresh_topup is not None and (
                    TopupStatus(fresh_topup.status) is TopupStatus.SUCCEEDED
                    or fresh_topup.journal_entry_id is not None
                ):
                    late_succeeded = True
                else:
                    locked.status = TipStatus.FAILED.value
                    locked.failure_reason = reason[:300]
                    locked.updated_at = ts
        if late_succeeded:
            return _settle_mpesa_transfer(session, tip, ts)
        session.refresh(locked)
        return locked

    current = session.get(Tip, tip_id, populate_existing=True)
    assert current is not None
    return current


def _fail_wallet_tip(session: Session, tip_id: UUID, reason: str, ts: datetime) -> Tip:
    release_read_transaction(session)
    with session.begin():
        locked = session.scalar(select(Tip).where(Tip.id == tip_id).with_for_update())
        assert locked is not None
        if TipStatus(locked.status) is TipStatus.PENDING:
            locked.status = TipStatus.FAILED.value
            locked.failure_reason = reason[:300]
            locked.updated_at = ts
    session.refresh(locked)
    return locked


def _confirm_tip(
    session: Session,
    tip_id: UUID,
    transfer_id: UUID,
    ts: datetime,
    *,
    allow_from_failed_mpesa: bool = False,
) -> Tip:
    release_read_transaction(session)
    with session.begin():
        locked = session.scalar(select(Tip).where(Tip.id == tip_id).with_for_update())
        assert locked is not None
        locked_status = TipStatus(locked.status)
        can_confirm = locked_status is TipStatus.PENDING or (
            allow_from_failed_mpesa
            and locked_status is TipStatus.FAILED
            and TipSource(locked.source) is TipSource.MPESA
        )
        if can_confirm:
            locked.status = TipStatus.CONFIRMED.value
            locked.transfer_id = transfer_id
            locked.failure_reason = None
            locked.confirmed_at = ts
            locked.updated_at = ts
            session.flush()
            enqueue_tip_payout_in_txn(session, locked, now=ts)
    session.refresh(locked)
    return locked


def _attach_topup(session: Session, tip_id: UUID, topup_id: UUID, ts: datetime) -> Tip:
    release_read_transaction(session)
    with session.begin():
        locked = session.scalar(select(Tip).where(Tip.id == tip_id).with_for_update())
        assert locked is not None
        if locked.topup_id is None:
            locked.topup_id = topup_id
            locked.updated_at = ts
    session.refresh(locked)
    return locked


def _settle_wallet_tip(session: Session, tip: Tip, ts: datetime) -> Tip:
    fan = session.get(User, tip.fan_user_id)
    creator = session.get(User, tip.creator_user_id)
    fan_wallet = session.scalar(
        select(LedgerAccount).where(LedgerAccount.owner_user_id == tip.fan_user_id)
    )
    assert fan is not None and creator is not None and fan_wallet is not None
    try:
        transfer_view = send(
            session,
            sender_user_id=fan.id,
            sender_handle=fan.handle,
            sender_wallet_id=fan_wallet.id,
            to_handle=creator.handle,
            amount_cents=tip.amount_cents,
            idempotency_key=f"tip:{tip.id}",
            note=f"Tip on {tip.post_id}",
        )
    except InsufficientFunds as exc:
        return _fail_wallet_tip(session, tip.id, str(exc), ts)
    return _confirm_tip(session, tip.id, transfer_view.id, ts)


def _ensure_mpesa_topup(session: Session, rails: Rails, tip: Tip, ts: datetime) -> Tip:
    if tip.phone_e164 is None or tip.provider is None:
        return tip
    provider = rails.for_topup(tip.provider)
    if provider is None:
        return tip
    fan_wallet = session.scalar(
        select(LedgerAccount).where(LedgerAccount.owner_user_id == tip.fan_user_id)
    )
    assert fan_wallet is not None
    topup_cents = tip.topup_amount_cents
    if topup_cents is None:
        quote = quote_p2p(session, sender_user_id=tip.fan_user_id, amount_cents=tip.amount_cents)
        topup_cents = ceil_to_shilling(quote.total_cents)
    topup_view = start_topup(
        session,
        provider,
        user_id=tip.fan_user_id,
        wallet_account_id=fan_wallet.id,
        phone=tip.phone_e164,
        amount_cents=topup_cents,
        idempotency_key=f"tip:{tip.id}:topup",
        now=ts,
    )
    return _attach_topup(session, tip.id, topup_view.id, ts)


def _settle_mpesa_transfer(session: Session, tip: Tip, ts: datetime) -> Tip:
    fan = session.get(User, tip.fan_user_id)
    creator = session.get(User, tip.creator_user_id)
    fan_wallet = session.scalar(
        select(LedgerAccount).where(LedgerAccount.owner_user_id == tip.fan_user_id)
    )
    assert fan is not None and creator is not None and fan_wallet is not None
    try:
        transfer_view = send(
            session,
            sender_user_id=fan.id,
            sender_handle=fan.handle,
            sender_wallet_id=fan_wallet.id,
            to_handle=creator.handle,
            amount_cents=tip.amount_cents,
            idempotency_key=f"tip:{tip.id}",
            note=f"Tip on {tip.post_id}",
        )
    except InsufficientFunds:
        current = session.get(Tip, tip.id, populate_existing=True)
        assert current is not None
        return current
    return _confirm_tip(session, tip.id, transfer_view.id, ts, allow_from_failed_mpesa=True)


def get_tip(
    session: Session,
    rails: Rails,
    *,
    tip_id: UUID,
    user_id: UUID,
    now: datetime | None = None,
) -> TipView:
    """Read a tip (visible only to its fan or creator) after attempting settlement."""
    tip = session.get(Tip, tip_id, populate_existing=True)
    if tip is None or user_id not in (tip.fan_user_id, tip.creator_user_id):
        raise TipNotFound("no such tip")
    settled = settle_tip(session, rails, tip_id, now=now)
    return _tip_view(session, settled, replay=False)


def creator_earnings(
    session: Session,
    *,
    creator_user_id: UUID,
    limit: int = 20,
) -> EarningsView:
    """Total confirmed tip earnings and recent confirmed tips for a creator."""
    capped = max(1, min(limit, 100))
    total_row = session.execute(
        select(
            func.coalesce(func.sum(Tip.amount_cents), 0),
            func.count(Tip.id),
        ).where(
            Tip.creator_user_id == creator_user_id,
            Tip.status == TipStatus.CONFIRMED.value,
        )
    ).one()
    total_cents = int(total_row[0])
    count = int(total_row[1])

    rows = session.execute(
        select(
            Tip.id,
            User.handle,
            Tip.post_id,
            Tip.amount_cents,
            Tip.confirmed_at,
            TipPayout,
            Cashout,
        )
        .join(User, User.id == Tip.fan_user_id)
        .outerjoin(TipPayout, TipPayout.tip_id == Tip.id)
        .outerjoin(Cashout, Cashout.id == TipPayout.cashout_id)
        .where(
            Tip.creator_user_id == creator_user_id,
            Tip.status == TipStatus.CONFIRMED.value,
        )
        .order_by(Tip.confirmed_at.desc(), Tip.id.desc())
        .limit(capped)
    ).all()

    recent = [
        EarningLine(
            tip_id=row[0],
            fan_handle=row[1],
            post_id=row[2],
            amount_cents=row[3],
            confirmed_at=row[4],
            payout_status=effective_status(row[5], row[6]),
        )
        for row in rows
        if row[4] is not None
    ]
    return EarningsView(total_cents=total_cents, count=count, recent=recent)


def _tip_id(fan_user_id: UUID, key: str) -> UUID:
    return uuid5(TIP_NS, f"{fan_user_id}:{key}")


def _require_tip_amount(value: object) -> int:
    amount = require_cents(value)
    if amount % 100 != 0:
        raise InvalidTip("tip amount must be a whole number of shillings")
    return amount


def _normalize_message(message: str | None) -> str | None:
    if message is None:
        return None
    trimmed = message.strip()
    if not trimmed:
        return None
    if len(trimmed) > 140:
        raise InvalidTip("tip message must be at most 140 characters")
    return trimmed


def _request_hash(
    post_id: str,
    source: TipSource,
    amount_cents: int,
    rail: str | None,
    phone_e164: str | None,
    message: str | None = None,
) -> str:
    payload: dict[str, str | int | None] = {
        "amount_cents": amount_cents,
        "phone": phone_e164,
        "post_id": post_id,
        "rail": rail,
        "source": source.value,
    }
    if message:
        payload["message"] = message
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _find_existing(session: Session, fan_user_id: UUID, key: str) -> Tip | None:
    return session.scalar(
        select(Tip).where(Tip.fan_user_id == fan_user_id, Tip.idempotency_key == key)
    )


def _replay_or_conflict(session: Session, existing: Tip, digest: str) -> TipView:
    if existing.request_hash != digest:
        raise IdempotencyConflict("Idempotency-Key was already used for a different tip")
    return _tip_view(session, existing, replay=True)


def _insert_or_replay(
    session: Session,
    tip: Tip,
    *,
    fan_user_id: UUID,
    key: str,
    digest: str,
) -> TipView | None:
    release_read_transaction(session)
    try:
        with session.begin():
            session.add(tip)
            session.flush()
            session.refresh(tip)
        return None
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
            raise
        session.rollback()
        existing = _find_existing(session, fan_user_id, key)
        if existing is None:
            raise
        return _replay_or_conflict(session, existing, digest)


def _tip_view(
    session: Session,
    tip: Tip,
    *,
    replay: bool,
    fan_handle: str | None = None,
    creator_handle: str | None = None,
    fee_cents: int | None = None,
) -> TipView:
    if fan_handle is None:
        fan = session.get(User, tip.fan_user_id)
        assert fan is not None
        fan_handle = fan.handle
    if creator_handle is None:
        creator = session.get(User, tip.creator_user_id)
        assert creator is not None
        creator_handle = creator.handle
    if fee_cents is None and tip.transfer_id is not None:
        transfer = session.get(Transfer, tip.transfer_id)
        if transfer is not None:
            fee_cents = transfer.fee_cents
    return TipView(
        id=tip.id,
        status=TipStatus(tip.status),
        source=TipSource(tip.source),
        post_id=tip.post_id,
        creator_handle=creator_handle,
        fan_handle=fan_handle,
        amount_cents=tip.amount_cents,
        fee_cents=fee_cents,
        topup_id=tip.topup_id,
        transfer_id=tip.transfer_id,
        failure_reason=tip.failure_reason,
        created_at=tip.created_at,
        confirmed_at=tip.confirmed_at,
        idempotent_replay=replay,
    )
