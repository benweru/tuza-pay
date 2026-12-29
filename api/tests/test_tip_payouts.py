"""Automatic creator payouts for settled tips: schema, instant/batch, idempotency, retries, HTTP."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from xmoney.identity.service import RegisteredUser, lookup_handle, register_user
from xmoney.ledger.money import Direction, PostCommand, PostingLine
from xmoney.ledger.service import get_balance, post_entry, trial_totals
from xmoney.ledger.system import MPESA_FLOAT
from xmoney.outbox.models import JobStatus, OutboxJob
from xmoney.outbox.service import Claim
from xmoney.outbox.worker import Outcome, drain, run_one
from xmoney.payments.cashouts import cashout_cap_cents, handle_b2c_callback, start_cashout
from xmoney.payments.daraja import parse_b2c_result, parse_stk_callback
from xmoney.payments.deps import Rails
from xmoney.payments.jobs import B2C_PAYMENT, dispatch_b2c_payment, send_due
from xmoney.payments.models import Cashout, CashoutStatus, Topup
from xmoney.payments.provider import (
    AccessToken,
    B2cAccepted,
    B2cPaymentRequest,
    B2cResult,
    StkCallback,
    StkPushAccepted,
    StkPushRequest,
    StkQueryResult,
)
from xmoney.payments.topups import handle_stk_callback
from xmoney.payouts.cli import main as payouts_cli_main
from xmoney.payouts.jobs import TIP_PAYOUT, dispatch_tip_payout
from xmoney.payouts.models import (
    CreatorPayoutSettings,
    PayoutMode,
    TipPayout,
    TipPayoutStatus,
)
from xmoney.payouts.service import (
    effective_status,
    enqueue_tip_payout_in_txn,
    get_settings_view,
    set_mode,
    sweep_batch,
)
from xmoney.tips.feed import list_posts
from xmoney.tips.models import Tip, TipSource, TipStatus
from xmoney.tips.service import create_tip, creator_earnings, get_tip
from xmoney.transfers.service import send


class FullScriptedRail:
    """In-memory STK + B2C rail stub for deterministic payout tests."""

    def __init__(self, name: str = "mock") -> None:
        self.name = name
        self.stk_pushes = 0
        self.b2c_payments = 0
        self.b2c_requests: list[B2cPaymentRequest] = []

    def obtain_token(self) -> AccessToken:
        return AccessToken(token="scripted", expires_in=3599)

    def stk_push(self, request: StkPushRequest) -> StkPushAccepted:
        self.stk_pushes += 1
        return StkPushAccepted(
            merchant_request_id=f"m-{self.stk_pushes}",
            checkout_request_id=f"ws_CO_{request.idempotency_key.split(':')[1][:12]}",
            response_code="0",
            response_description="Success. Request accepted for processing",
            customer_message="Success. Request accepted for processing",
        )

    def stk_query(self, checkout_request_id: str) -> StkQueryResult:
        return StkQueryResult(
            checkout_request_id=checkout_request_id,
            processing=False,
            result_code=0,
            result_desc="The service request is processed successfully.",
            outcome=None,
        )

    def parse_stk_callback(self, payload: object) -> StkCallback:
        return parse_stk_callback(payload)

    def b2c_payment(self, request: B2cPaymentRequest) -> B2cAccepted:
        self.b2c_payments += 1
        self.b2c_requests.append(request)
        return B2cAccepted(
            conversation_id=f"AG_{request.originator_conversation_id[:12]}",
            originator_conversation_id=request.originator_conversation_id,
            response_code="0",
            response_description="Accept the service request successfully.",
        )

    def parse_b2c_result(self, payload: object) -> B2cResult:
        return parse_b2c_result(payload)


def _credit_wallet(db: Session, wallet_id: UUID, cents: int, *, key: str) -> None:
    post_entry(
        db,
        PostCommand(
            idempotency_key=key,
            description="Test funding",
            postings=(
                PostingLine(MPESA_FLOAT.id, Direction.DEBIT, cents),
                PostingLine(wallet_id, Direction.CREDIT, cents),
            ),
        ),
    )


def _balance(db: Session, account_id: UUID) -> int:
    db.rollback()
    return get_balance(db, account_id).balance_cents


def _stk_success_callback(checkout_id: str, shillings: int) -> dict[str, Any]:
    return {
        "Body": {
            "stkCallback": {
                "MerchantRequestID": "m-1",
                "CheckoutRequestID": checkout_id,
                "ResultCode": 0,
                "ResultDesc": "The service request is processed successfully.",
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": shillings},
                        {"Name": "MpesaReceiptNumber", "Value": "SBOXAUTO01"},
                        {"Name": "PhoneNumber", "Value": 254712345000},
                    ]
                },
            }
        }
    }


def _b2c_result_callback(cashout: Cashout, *, code: int = 0) -> dict[str, Any]:
    result: dict[str, Any] = {
        "ResultType": 0,
        "ResultCode": code,
        "ResultDesc": "The service request is processed successfully." if code == 0 else "Failed",
        "OriginatorConversationID": cashout.originator_conversation_id,
        "ConversationID": cashout.conversation_id,
        "TransactionID": "SBOXB2C001" if code == 0 else None,
    }
    if code == 0:
        result["ResultParameters"] = {
            "ResultParameter": [
                {"Key": "TransactionAmount", "Value": cashout.amount_cents // 100},
                {"Key": "TransactionReceipt", "Value": "SBOXB2C001"},
            ]
        }
    return {"Result": result}


@pytest.fixture(autouse=True)
def _seed_posts(insert_seed_posts: None) -> None:
    return None


def _setup_users(db: Session) -> tuple[RegisteredUser, RegisteredUser, str]:
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    # list_posts starts a read transaction; the schema test opens its own with db.begin().
    db.rollback()
    return fan, creator, post.id


# --- 1. Schema constraints ---


def test_schema_constraints_on_settings_and_tip_payouts(db: Session) -> None:
    fan, creator, post_id = _setup_users(db)

    # Bad mode on creator_payout_settings
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(CreatorPayoutSettings(user_id=creator.id, mode="weekly"))
    db.rollback()

    # Create a real tip to test tip_payouts constraints
    tip_id = uuid4()
    with db.begin():
        db.add(
            Tip(
                id=tip_id,
                fan_user_id=fan.id,
                creator_user_id=creator.id,
                post_id=post_id,
                source=TipSource.WALLET.value,
                status=TipStatus.FAILED.value,
                amount_cents=10_000,
                idempotency_key="schema-tip",
                request_hash="a" * 64,
            )
        )

    # Invalid status ('submitted' is not in ('queued', 'sent', 'failed', 'cancelled'))
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(
                TipPayout(
                    id=uuid4(),
                    tip_id=tip_id,
                    creator_user_id=creator.id,
                    mode=PayoutMode.INSTANT.value,
                    status="submitted",
                    amount_cents=10_000,
                    phone_e164=creator.phone_e164,
                )
            )
    db.rollback()

    # status='sent' requires cashout_id IS NOT NULL
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(
                TipPayout(
                    id=uuid4(),
                    tip_id=tip_id,
                    creator_user_id=creator.id,
                    mode=PayoutMode.INSTANT.value,
                    status=TipPayoutStatus.SENT.value,
                    amount_cents=10_000,
                    phone_e164=creator.phone_e164,
                    cashout_id=None,
                )
            )
    db.rollback()

    # Non-whole shilling rejected
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(
                TipPayout(
                    id=uuid4(),
                    tip_id=tip_id,
                    creator_user_id=creator.id,
                    mode=PayoutMode.INSTANT.value,
                    status=TipPayoutStatus.QUEUED.value,
                    amount_cents=10_050,
                    phone_e164=creator.phone_e164,
                )
            )
    db.rollback()


# --- 2. Default manual mode ---


def test_default_settings_manual_and_no_auto_payout(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-manual")

    settings = get_settings_view(db, user_id=creator.id)
    assert settings.mode is PayoutMode.MANUAL
    assert settings.phone_e164 is None
    assert settings.effective_phone_e164 == creator.phone_e164
    assert settings.auto_since is None

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-manual-1",
    )
    assert view.status is TipStatus.CONFIRMED
    assert db.scalar(select(func.count()).select_from(TipPayout)) == 0
    assert db.scalar(select(func.count()).select_from(OutboxJob)) == 0
    assert db.scalar(select(func.count()).select_from(Cashout)) == 0

    earnings = creator_earnings(db, creator_user_id=creator.id)
    assert len(earnings.recent) == 1
    assert earnings.recent[0].payout_status is None


# --- 3. Settings transitions & auto_since ---


def test_set_mode_sets_and_clears_auto_since_and_normalizes_phone(db: Session) -> None:
    _, creator, _ = _setup_users(db)
    t0 = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)
    t1 = t0 + timedelta(minutes=10)
    t2 = t0 + timedelta(minutes=20)

    s1 = set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, phone="+254 711-999-888", now=t0)
    assert s1.mode is PayoutMode.INSTANT
    assert s1.phone_e164 == "+254711999888"
    assert s1.effective_phone_e164 == "+254711999888"
    assert s1.auto_since == t0

    # Switching instant -> batch preserves auto_since
    s2 = set_mode(db, user_id=creator.id, mode=PayoutMode.BATCH, phone=None, now=t1)
    assert s2.mode is PayoutMode.BATCH
    assert s2.phone_e164 is None
    assert s2.effective_phone_e164 == creator.phone_e164
    assert s2.auto_since == t0

    # Switching back to manual clears auto_since
    s3 = set_mode(db, user_id=creator.id, mode=PayoutMode.MANUAL, now=t2)
    assert s3.mode is PayoutMode.MANUAL
    assert s3.auto_since is None


# --- 4. auto_since gate ---


def test_tip_before_auto_since_skips_payout_but_after_enqueues(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-auto-since")

    t_early = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)
    t_switch = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
    t_late = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)

    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, now=t_switch)
    early = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-before-auto-since",
        now=t_early,
    )
    assert db.scalar(select(TipPayout).where(TipPayout.tip_id == early.id)) is None

    late = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-after-auto-since",
        now=t_late,
    )
    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == late.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.QUEUED.value


# --- 5. Instant mode: enqueue only in _confirm_tip ---


def test_instant_wallet_tip_enqueues_without_calling_cashout_in_confirm_txn(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-inst-1")
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT)

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-instant-enqueue",
    )
    assert view.status is TipStatus.CONFIRMED

    # No cash-out yet — only the TipPayout row and tip.payout outbox job exist
    assert db.scalar(select(func.count()).select_from(Cashout)) == 0
    assert rail.b2c_payments == 0

    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.QUEUED.value
    assert payout.mode == PayoutMode.INSTANT.value
    assert payout.group_id == payout.id
    assert payout.amount_cents == 10_000
    assert payout.phone_e164 == creator.phone_e164

    job = db.scalar(select(OutboxJob).where(OutboxJob.kind == TIP_PAYOUT))
    assert job is not None
    assert job.dedupe_key == f"{TIP_PAYOUT}:{payout.id}"
    assert job.payload == {"payout_id": str(payout.id)}

    earnings = creator_earnings(db, creator_user_id=creator.id)
    assert earnings.recent[0].payout_status == "queued"


# --- 5. Instant mode: full B2C flow & earnings status ---


def test_instant_wallet_tip_full_b2c_payout_flow_and_earnings_status(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-inst-full")
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT)

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=15_000,
        source=TipSource.WALLET,
        idempotency_key="tip-instant-full",
    )

    send_due(db, rail)
    assert rail.b2c_payments == 1
    assert rail.b2c_requests[0].amount_cents == 15_000
    assert rail.b2c_requests[0].phone_e164 == creator.phone_e164

    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.SENT.value
    assert payout.cashout_id is not None

    cashout = db.get(Cashout, payout.cashout_id, populate_existing=True)
    assert cashout is not None
    assert cashout.status == CashoutStatus.PENDING.value
    assert cashout.idempotency_key == f"tip-payout:{payout.id}"

    earnings_pending = creator_earnings(db, creator_user_id=creator.id)
    assert earnings_pending.recent[0].payout_status == "pending"

    handle_b2c_callback(db, rail, _b2c_result_callback(cashout, code=0), timed_out=False)
    earnings_paid = creator_earnings(db, creator_user_id=creator.id)
    assert earnings_paid.recent[0].payout_status == "succeeded"
    assert _balance(db, creator.wallet_account_id) == 0
    debits, credits = trial_totals(db)
    assert debits == credits


# --- 6. Instant M-PESA tip triggers payout on settlement ---


def test_instant_mpesa_tip_triggers_payout_on_settlement(db: Session) -> None:
    rail = FullScriptedRail()
    rails = Rails.of(rail)
    fan, creator, post_id = _setup_users(db)
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT)

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-mpesa-auto",
    )
    assert started.topup_id is not None
    assert db.scalar(select(func.count()).select_from(TipPayout)) == 0

    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(
        db, rail, _stk_success_callback(topup.checkout_request_id, topup.amount_cents // 100)
    )

    confirmed = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
    assert confirmed.status is TipStatus.CONFIRMED

    # Payout queued on settlement, then dispatched by worker
    send_due(db, rail)
    assert rail.b2c_payments == 1
    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == started.id))
    assert payout is not None and payout.status == TipPayoutStatus.SENT.value
    assert payout.cashout_id is not None


# --- 7. Phone snapshot at confirmation time ---


def test_instant_payout_uses_phone_override_snapshot(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-phone")
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, phone="+254799111222")

    create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-phone-snap",
    )

    # Creator changes phone AFTER tip was confirmed
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, phone="+254700333444")

    send_due(db, rail)
    assert rail.b2c_payments == 1
    assert rail.b2c_requests[0].phone_e164 == "+254799111222"


# --- 8. Enqueue idempotency (ON CONFLICT tip_id DO NOTHING) ---


def test_enqueue_tip_payout_idempotent_on_conflict_tip_id(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-idem-enq")
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT)

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-idem-enq",
    )
    tip = db.get(Tip, view.id, populate_existing=True)
    assert tip is not None
    first = db.scalar(select(TipPayout).where(TipPayout.tip_id == tip.id))
    assert first is not None

    db.rollback()
    with db.begin():
        again = enqueue_tip_payout_in_txn(db, tip, now=datetime.now(UTC))
    assert again is not None
    assert again.id == first.id
    assert db.scalar(select(func.count()).select_from(TipPayout)) == 1
    assert db.scalar(select(func.count()).select_from(OutboxJob)) == 1


# --- 9. Worker crash-recovery idempotency ---


def test_dispatch_tip_payout_idempotent_on_retry_after_cashout_created(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-crash-retry")
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT)

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-crash-retry",
    )
    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None

    # Simulate crash after start_cashout committed, before tip_payouts was marked sent
    pre_cashout = start_cashout(
        db,
        rail,
        user_id=creator.id,
        wallet_account_id=creator.wallet_account_id,
        phone=payout.phone_e164,
        amount_cents=payout.amount_cents,
        idempotency_key=f"tip-payout:{payout.id}",
    )

    claim = Claim(
        id=uuid4(),
        kind=TIP_PAYOUT,
        payload={"payout_id": str(payout.id)},
        attempt=2,
        max_attempts=5,
        token=uuid4(),
    )
    dispatch_tip_payout(db, rail, claim)

    refreshed = db.get(TipPayout, payout.id, populate_existing=True)
    assert refreshed is not None
    assert refreshed.status == TipPayoutStatus.SENT.value
    assert refreshed.cashout_id == pre_cashout.id
    assert db.scalar(select(func.count()).select_from(Cashout)) == 1


# --- 10. Batch mode: groups multiple tips into one cash-out ---


def test_batch_mode_groups_multiple_tips_into_one_cashout_on_sweep(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 100_000, key="fund-batch")
    set_mode(db, user_id=creator.id, mode=PayoutMode.BATCH)

    t1 = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-batch-1",
    )
    t2 = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=25_000,
        source=TipSource.WALLET,
        idempotency_key="tip-batch-2",
    )

    # Queued with group_id=None and no outbox jobs yet
    rows = db.scalars(select(TipPayout).order_by(TipPayout.created_at, TipPayout.id)).all()
    assert len(rows) == 2
    assert all(r.group_id is None and r.status == TipPayoutStatus.QUEUED.value for r in rows)
    assert db.scalar(select(func.count()).select_from(OutboxJob)) == 0

    # First sweep groups them into 1 group; second sweep is a no-op
    assert sweep_batch(db) == 1
    assert sweep_batch(db) == 0

    send_due(db, rail)
    assert rail.b2c_payments == 1
    assert rail.b2c_requests[0].amount_cents == 35_000

    p1 = db.scalar(select(TipPayout).where(TipPayout.tip_id == t1.id))
    p2 = db.scalar(select(TipPayout).where(TipPayout.tip_id == t2.id))
    assert p1 is not None and p2 is not None
    assert p1.status == TipPayoutStatus.SENT.value
    assert p2.status == TipPayoutStatus.SENT.value
    assert p1.group_id == p2.group_id
    assert p1.cashout_id is not None and p1.cashout_id == p2.cashout_id
    assert db.scalar(select(func.count()).select_from(Cashout)) == 1


# --- 11. Batch sweep respects cashout_cap_cents() ---


def test_batch_sweep_splits_groups_at_cashout_cap(
    db: Session, configure: Callable[..., None]
) -> None:
    configure(TOPUP_MAX_CENTS="25000")
    assert cashout_cap_cents() == 25_000

    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 100_000, key="fund-cap-split")
    set_mode(db, user_id=creator.id, mode=PayoutMode.BATCH)

    for i in (1, 2):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post_id,
            amount_cents=15_000,
            source=TipSource.WALLET,
            idempotency_key=f"tip-cap-split-{i}",
        )

    assert sweep_batch(db) == 2
    send_due(db, rail)
    assert rail.b2c_payments == 2
    assert [req.amount_cents for req in rail.b2c_requests] == [15_000, 15_000]


# --- 12. Switching to manual cancels ungrouped batch payouts ---


def test_switching_to_manual_cancels_ungrouped_batch_payouts(db: Session) -> None:
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-cancel")
    set_mode(db, user_id=creator.id, mode=PayoutMode.BATCH)

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-cancel-batch",
    )

    set_mode(db, user_id=creator.id, mode=PayoutMode.MANUAL)
    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.CANCELLED.value
    assert sweep_batch(db) == 0

    earnings = creator_earnings(db, creator_user_id=creator.id)
    assert earnings.recent[0].payout_status == "cancelled"


# --- 13. InsufficientFunds retries with backoff then fails permanently ---


def test_insufficient_funds_retries_with_backoff_then_fails_permanently(
    db: Session, configure: Callable[..., None]
) -> None:
    configure(OUTBOX_MAX_ATTEMPTS="3", OUTBOX_BACKOFF_BASE_SECONDS="10")
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    other = register_user(db, handle="baraka", phone="+254733111000")
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-insuff")
    t0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, now=t0 - timedelta(hours=1))
    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-insuff",
        now=t0,
    )

    # Creator spends the tip before the payout worker runs
    send(
        db,
        sender_user_id=creator.id,
        sender_handle=creator.handle,
        sender_wallet_id=creator.wallet_account_id,
        to_handle=other.handle,
        amount_cents=10_000,
        idempotency_key="creator-spends-tip",
    )

    current_now = t0 + timedelta(seconds=1)
    handlers = {
        TIP_PAYOUT: lambda claim: dispatch_tip_payout(db, rail, claim, now=current_now),
        B2C_PAYMENT: lambda claim: dispatch_b2c_payment(db, rail, claim, now=current_now),
    }

    # Attempt 1 -> RETRY (payout remains queued)
    assert run_one(db, handlers, now=current_now) is Outcome.RETRY
    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None and payout.status == TipPayoutStatus.QUEUED.value

    # Attempt 2 (advance past backoff) -> RETRY
    current_now = t0 + timedelta(minutes=2)
    assert run_one(db, handlers, now=current_now) is Outcome.RETRY
    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None and payout.status == TipPayoutStatus.QUEUED.value

    # Attempt 3 (max_attempts reached) -> DEAD and payout committed as FAILED
    current_now = t0 + timedelta(minutes=10)
    assert run_one(db, handlers, now=current_now) is Outcome.DEAD

    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.FAILED.value
    assert payout.failure_reason is not None
    assert payout.cashout_id is None

    job = db.scalar(select(OutboxJob).where(OutboxJob.kind == TIP_PAYOUT))
    assert job is not None and job.status == JobStatus.DEAD.value


# --- 14. InsufficientFunds recovers when funds arrive before max_attempts ---


def test_insufficient_funds_recovers_when_funds_arrive_before_max_attempts(
    db: Session, configure: Callable[..., None]
) -> None:
    configure(OUTBOX_MAX_ATTEMPTS="3", OUTBOX_BACKOFF_BASE_SECONDS="10")
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    other = register_user(db, handle="baraka", phone="+254733111000")
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-recover")
    t0 = datetime(2026, 12, 19, 11, 0, tzinfo=UTC)
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, now=t0 - timedelta(hours=1))
    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-recover",
        now=t0,
    )
    send(
        db,
        sender_user_id=creator.id,
        sender_handle=creator.handle,
        sender_wallet_id=creator.wallet_account_id,
        to_handle=other.handle,
        amount_cents=10_000,
        idempotency_key="creator-spends-before-retry",
    )

    current_now = t0 + timedelta(seconds=1)
    handlers = {
        TIP_PAYOUT: lambda claim: dispatch_tip_payout(db, rail, claim, now=current_now),
        B2C_PAYMENT: lambda claim: dispatch_b2c_payment(db, rail, claim, now=current_now),
    }
    assert run_one(db, handlers, now=current_now) is Outcome.RETRY

    # Funds arrive before next retry
    _credit_wallet(db, creator.wallet_account_id, 10_000, key="creator-replenish")
    current_now = t0 + timedelta(minutes=2)
    tally = drain(db, handlers, now=current_now)
    assert tally.done == 2  # tip.payout + b2c.payment

    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.SENT.value
    assert payout.cashout_id is not None


# --- 15. Over-cap payout commits failed BEFORE PermanentFailure ---


def test_over_cap_payout_fails_permanently_and_commits_before_dlq(
    db: Session, configure: Callable[..., None]
) -> None:
    configure(TOPUP_MAX_CENTS="5000")
    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-over-cap")
    t0 = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    set_mode(db, user_id=creator.id, mode=PayoutMode.INSTANT, now=t0 - timedelta(hours=1))
    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,  # exceeds 5,000 cap
        source=TipSource.WALLET,
        idempotency_key="tip-over-cap",
        now=t0,
    )

    handlers = {TIP_PAYOUT: lambda claim: dispatch_tip_payout(db, rail, claim, now=t0)}
    assert run_one(db, handlers, now=t0) is Outcome.DEAD

    payout = db.scalar(select(TipPayout).where(TipPayout.tip_id == view.id))
    assert payout is not None
    assert payout.status == TipPayoutStatus.FAILED.value
    assert payout.failure_reason is not None and "cannot exceed" in payout.failure_reason
    assert payout.cashout_id is None
    assert db.scalar(select(func.count()).select_from(Cashout)) == 0
    assert effective_status(payout, None) == "failed"


# --- 16. HTTP routes (session current_user only) & earnings payout_status ---


def test_payout_settings_http_routes_session_only_and_earnings_chip(
    client: TestClient, sign_up: Callable[..., dict[str, Any]], db: Session
) -> None:
    rail = FullScriptedRail(name="mock")
    from xmoney.main import app
    from xmoney.payments.deps import get_rails

    app.dependency_overrides[get_rails] = lambda: Rails.of(rail)
    try:
        # Unauthenticated requests rejected with 401
        assert client.get("/v1/creator/payout-settings").status_code == 401
        assert (
            client.put("/v1/creator/payout-settings", json={"mode": "instant"}).status_code == 401
        )

        # Creator signs in and configures instant payout
        sign_up("shiku_cooks", "+254711444000")
        initial = client.get("/v1/creator/payout-settings")
        assert initial.status_code == 200
        assert initial.json()["mode"] == "manual"
        assert initial.json()["effective_phone_e164"] == "+254711444000"

        # Invalid phone / extra field rejected
        bad_phone = client.put(
            "/v1/creator/payout-settings", json={"mode": "instant", "phone": "not-a-phone"}
        )
        assert bad_phone.status_code == 422
        extra = client.put(
            "/v1/creator/payout-settings", json={"mode": "instant", "user_id": str(uuid4())}
        )
        assert extra.status_code == 422

        updated = client.put(
            "/v1/creator/payout-settings",
            json={"mode": "instant", "phone": "+254711555666"},
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["mode"] == "instant"
        assert body["phone_e164"] == "+254711555666"
        assert body["auto_since"] is not None

        # Fan tips creator; creator's earnings endpoint surfaces payout_status
        fan_client = TestClient(app)
        try:
            sign_up("amina", "+254712345000", http=fan_client)
            fan_rec = lookup_handle(db, "amina")
            _credit_wallet(db, fan_rec.wallet_account_id, 50_000, key="fund-http-payout")
            post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

            tipped = fan_client.post(
                "/v1/tips",
                headers={"Idempotency-Key": "http-auto-tip-1"},
                json={"post_id": post.id, "amount_cents": 10_000, "source": "wallet"},
            )
            assert tipped.status_code == 201
        finally:
            fan_client.close()

        earnings_q = client.get("/v1/creator/earnings")
        assert earnings_q.status_code == 200
        assert earnings_q.json()["recent"][0]["payout_status"] == "queued"

        send_due(db, rail)
        earnings_p = client.get("/v1/creator/earnings")
        assert earnings_p.status_code == 200
        assert earnings_p.json()["recent"][0]["payout_status"] == "pending"
    finally:
        app.dependency_overrides.pop(get_rails, None)


# --- 17. CLI sweep ---


def test_cli_sweep_enqueues_batch_payouts(
    db: Session, engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.orm import sessionmaker

    rail = FullScriptedRail()
    fan, creator, post_id = _setup_users(db)
    _credit_wallet(db, fan.wallet_account_id, 50_000, key="fund-cli")
    set_mode(db, user_id=creator.id, mode=PayoutMode.BATCH)

    create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post_id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-cli-sweep",
    )
    assert db.scalar(select(func.count()).select_from(OutboxJob)) == 0

    monkeypatch.setattr(
        "xmoney.payouts.cli.get_sessionmaker",
        lambda: sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )
    payouts_cli_main(["sweep"])
    count = db.scalar(
        select(func.count()).select_from(OutboxJob).where(OutboxJob.kind == TIP_PAYOUT)
    )
    assert count == 1
