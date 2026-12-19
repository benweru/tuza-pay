"""Creator payout settings, transactional tip payout enqueueing, and batch sweep."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from xmoney.db import release_read_transaction
from xmoney.identity.models import User
from xmoney.identity.validators import normalize_phone
from xmoney.outbox.service import enqueue
from xmoney.payments.cashouts import cashout_cap_cents
from xmoney.payments.models import Cashout
from xmoney.payouts.models import CreatorPayoutSettings, PayoutMode, TipPayout, TipPayoutStatus
from xmoney.tips.models import Tip

TIP_PAYOUT = "tip.payout"


@dataclass(frozen=True)
class PayoutSettingsView:
    mode: PayoutMode
    phone_e164: str | None
    effective_phone_e164: str
    auto_since: datetime | None
    updated_at: datetime | None


def get_settings_view(session: Session, *, user_id: UUID) -> PayoutSettingsView:
    """Return the creator's payout preference, defaulting to manual on their registered phone."""
    user = session.get(User, user_id)
    assert user is not None
    row = session.get(CreatorPayoutSettings, user_id)
    if row is None:
        return PayoutSettingsView(
            mode=PayoutMode.MANUAL,
            phone_e164=None,
            effective_phone_e164=user.phone_e164,
            auto_since=None,
            updated_at=None,
        )
    return PayoutSettingsView(
        mode=PayoutMode(row.mode),
        phone_e164=row.phone_e164,
        effective_phone_e164=row.phone_e164 or user.phone_e164,
        auto_since=row.auto_since,
        updated_at=row.updated_at,
    )


def set_mode(
    session: Session,
    *,
    user_id: UUID,
    mode: PayoutMode,
    phone: str | None = None,
    now: datetime | None = None,
) -> PayoutSettingsView:
    """Update the creator's automatic payout mode and optional M-PESA phone override.

    Locks the settings row `FOR UPDATE`. Switching to `manual` cancels any
    ungrouped queued batch payouts so they are not swept after opting out.
    """
    normalized_phone = normalize_phone(phone) if phone is not None and phone.strip() != "" else None
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        existing = session.scalar(
            select(CreatorPayoutSettings)
            .where(CreatorPayoutSettings.user_id == user_id)
            .with_for_update()
        )
        if mode is PayoutMode.MANUAL:
            auto_since: datetime | None = None
        elif (
            existing is None
            or existing.auto_since is None
            or PayoutMode(existing.mode) is PayoutMode.MANUAL
        ):
            auto_since = ts
        else:
            auto_since = existing.auto_since

        if existing is None:
            session.add(
                CreatorPayoutSettings(
                    user_id=user_id,
                    mode=mode.value,
                    phone_e164=normalized_phone,
                    auto_since=auto_since,
                    updated_at=ts,
                )
            )
        else:
            existing.mode = mode.value
            existing.phone_e164 = normalized_phone
            existing.auto_since = auto_since
            existing.updated_at = ts

        if mode is PayoutMode.MANUAL:
            ungrouped = session.scalars(
                select(TipPayout)
                .where(
                    TipPayout.creator_user_id == user_id,
                    TipPayout.mode == PayoutMode.BATCH.value,
                    TipPayout.status == TipPayoutStatus.QUEUED.value,
                    TipPayout.group_id.is_(None),
                )
                .with_for_update()
            ).all()
            for payout in ungrouped:
                payout.status = TipPayoutStatus.CANCELLED.value
                payout.updated_at = ts

    return get_settings_view(session, user_id=user_id)


def enqueue_tip_payout_in_txn(
    session: Session,
    tip: Tip,
    *,
    now: datetime,
) -> TipPayout | None:
    """Create a tip_payouts row inside the caller's tip-confirmation transaction.

    Never commits and never calls `start_cashout`. Locks `creator_payout_settings`
    `FOR UPDATE`, assigns the payout UUID in Python before insert, and guards
    idempotency with `ON CONFLICT (tip_id) DO NOTHING`.

    For `instant` mode, sets `group_id = payout_id` and enqueues `tip.payout` in
    the same transaction. For `batch` mode, leaves `group_id = NULL` for `sweep_batch`.
    """
    settings = session.scalar(
        select(CreatorPayoutSettings)
        .where(CreatorPayoutSettings.user_id == tip.creator_user_id)
        .with_for_update()
    )
    if settings is None or PayoutMode(settings.mode) is PayoutMode.MANUAL:
        return None

    confirmed_at = tip.confirmed_at
    auto_since = settings.auto_since
    if confirmed_at is not None and auto_since is not None and confirmed_at < auto_since:
        return None

    creator = session.get(User, tip.creator_user_id)
    assert creator is not None
    phone_e164 = settings.phone_e164 or creator.phone_e164
    mode = PayoutMode(settings.mode)
    payout_id = uuid4()
    group_id = payout_id if mode is PayoutMode.INSTANT else None

    inserted_id: UUID | None = session.scalar(
        pg_insert(TipPayout)
        .values(
            id=payout_id,
            tip_id=tip.id,
            creator_user_id=tip.creator_user_id,
            mode=mode.value,
            status=TipPayoutStatus.QUEUED.value,
            amount_cents=tip.amount_cents,
            phone_e164=phone_e164,
            group_id=group_id,
            cashout_id=None,
            failure_reason=None,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["tip_id"])
        .returning(TipPayout.id)
    )
    if inserted_id is None:
        return session.scalar(select(TipPayout).where(TipPayout.tip_id == tip.id))

    if mode is PayoutMode.INSTANT:
        enqueue(
            session,
            TIP_PAYOUT,
            {"payout_id": str(payout_id)},
            dedupe_key=f"{TIP_PAYOUT}:{payout_id}",
            now=now,
        )
    return session.get(TipPayout, inserted_id)


def sweep_batch(
    session: Session,
    *,
    creator_user_id: UUID | None = None,
    now: datetime | None = None,
) -> int:
    """Group ungrouped queued batch payouts per creator+phone under the B2C cap and enqueue jobs.

    Safe to repeat: already-grouped rows have `group_id IS NOT NULL` and are skipped.
    Returns the number of payout groups enqueued.
    """
    ts = now or datetime.now(UTC)
    cap = cashout_cap_cents()
    release_read_transaction(session)
    groups_enqueued = 0
    with session.begin():
        stmt = (
            select(TipPayout)
            .where(
                TipPayout.status == TipPayoutStatus.QUEUED.value,
                TipPayout.mode == PayoutMode.BATCH.value,
                TipPayout.group_id.is_(None),
            )
            .order_by(TipPayout.created_at, TipPayout.id)
            .with_for_update(skip_locked=True)
        )
        if creator_user_id is not None:
            stmt = stmt.where(TipPayout.creator_user_id == creator_user_id)
        rows = session.scalars(stmt).all()
        if not rows:
            return 0

        buckets: dict[tuple[UUID, str], list[TipPayout]] = defaultdict(list)
        for row in rows:
            buckets[(row.creator_user_id, row.phone_e164)].append(row)

        for bucket in buckets.values():
            for group in _pack_under_cap(bucket, cap):
                lead = group[0]
                for item in group:
                    item.group_id = lead.id
                    item.updated_at = ts
                session.flush()
                enqueue(
                    session,
                    TIP_PAYOUT,
                    {"payout_id": str(lead.id)},
                    dedupe_key=f"{TIP_PAYOUT}:{lead.id}",
                    now=ts,
                )
                groups_enqueued += 1
    return groups_enqueued


def effective_status(payout: TipPayout | None, cashout: Cashout | None) -> str | None:
    """Derive the creator-visible payout status for a confirmed tip."""
    if payout is None:
        return None
    status = TipPayoutStatus(payout.status)
    if status is TipPayoutStatus.SENT:
        if cashout is not None:
            return cashout.status
        return TipPayoutStatus.SENT.value
    return status.value


def _pack_under_cap(rows: list[TipPayout], cap: int) -> list[list[TipPayout]]:
    """Split rows into contiguous groups whose summed amount_cents stays within `cap`.

    A single row larger than `cap` becomes its own group so the worker fails it
    permanently with a clear reason rather than blocking smaller tips.
    """
    groups: list[list[TipPayout]] = []
    current: list[TipPayout] = []
    running = 0
    for row in rows:
        if current and running + row.amount_cents > cap:
            groups.append(current)
            current = []
            running = 0
        current.append(row)
        running += row.amount_cents
        if running >= cap:
            groups.append(current)
            current = []
            running = 0
    if current:
        groups.append(current)
    return groups
