"""Creator tips (Tuza): feed, schema constraints, wallet and M-PESA flows, earnings, and HTTP."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from xmoney.demo import seed
from xmoney.errors import (
    IdempotencyConflict,
    InsufficientFunds,
    InvalidAmount,
    InvalidTip,
    PostNotFound,
    TipNotFound,
    UserNotFound,
)
from xmoney.identity.service import RegisteredUser, lookup_handle, register_user
from xmoney.ledger.service import get_balance, trial_totals
from xmoney.ledger.system import FEES
from xmoney.payments.daraja import parse_stk_callback
from xmoney.payments.deps import Rails
from xmoney.payments.jobs import send_due
from xmoney.payments.models import Topup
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
from xmoney.payments.topups import handle_stk_callback, start_topup
from xmoney.social.models import Post
from xmoney.tips.feed import get_post, list_posts
from xmoney.tips.models import Tip, TipSource, TipStatus
from xmoney.tips.service import (
    ceil_to_shilling,
    create_tip,
    creator_earnings,
    get_tip,
    settle_tip,
)
from xmoney.transfers.fees import quote_p2p
from xmoney.transfers.models import Transfer
from xmoney.transfers.service import send


class ScriptedRail:
    """Minimal STK rail stub whose push and query answers are controlled by tests."""

    def __init__(self, name: str = "scripted") -> None:
        self.name = name
        self.query_result: StkQueryResult = StkQueryResult(
            checkout_request_id="",
            processing=False,
            result_code=0,
            result_desc="The service request is processed successfully.",
            outcome=None,
        )
        self.pushes = 0
        self.queries = 0

    def obtain_token(self) -> AccessToken:
        return AccessToken(token="scripted", expires_in=3599)

    def stk_push(self, request: StkPushRequest) -> StkPushAccepted:
        self.pushes += 1
        return StkPushAccepted(
            merchant_request_id=f"m-{self.pushes}",
            checkout_request_id=f"ws_CO_{request.idempotency_key.split(':')[1][:12]}",
            response_code="0",
            response_description="Success. Request accepted for processing",
            customer_message="Success. Request accepted for processing",
        )

    def stk_query(self, checkout_request_id: str) -> StkQueryResult:
        self.queries += 1
        return StkQueryResult(
            checkout_request_id=checkout_request_id,
            processing=self.query_result.processing,
            result_code=self.query_result.result_code,
            result_desc=self.query_result.result_desc,
            outcome=self.query_result.outcome,
        )

    def parse_stk_callback(self, payload: object) -> StkCallback:
        return parse_stk_callback(payload)

    def b2c_payment(self, request: B2cPaymentRequest) -> B2cAccepted:
        raise RuntimeError("scripted rail is STK-only")

    def parse_b2c_result(self, payload: object) -> B2cResult:
        raise RuntimeError("scripted rail is STK-only")


def _callback(
    checkout: str, *, code: int = 0, shillings: int = 100, receipt: str = "SBOXTIP0001"
) -> dict[str, Any]:
    callback: dict[str, Any] = {
        "MerchantRequestID": "m-1",
        "CheckoutRequestID": checkout,
        "ResultCode": code,
        "ResultDesc": "ok" if code == 0 else "cancelled by user",
    }
    if code == 0:
        callback["CallbackMetadata"] = {
            "Item": [
                {"Name": "Amount", "Value": shillings},
                {"Name": "MpesaReceiptNumber", "Value": receipt},
                {"Name": "PhoneNumber", "Value": 254712345000},
            ]
        }
    return {"Body": {"stkCallback": callback}}


def _fund_wallet(
    db: Session, rail: ScriptedRail, user: RegisteredUser, amount_cents: int, *, key: str = "fund"
) -> None:
    view = start_topup(
        db,
        rail,
        user_id=user.id,
        wallet_account_id=user.wallet_account_id,
        phone=user.phone_e164,
        amount_cents=amount_cents,
        idempotency_key=key,
    )
    send_due(db, rail)
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(
        db, rail, _callback(topup.checkout_request_id, shillings=amount_cents // 100)
    )


def _balance(db: Session, account_id: UUID) -> int:
    db.rollback()
    return get_balance(db, account_id).balance_cents


@pytest.fixture(autouse=True)
def _seed_posts(insert_seed_posts: None) -> None:
    return None


# --- A1: Feed ---


def test_feed_lists_seeded_posts(db: Session) -> None:
    posts = list_posts(db)
    assert len(posts) == 4
    handles = {p.creator_handle for p in posts}
    assert handles == {"shiku_cooks", "nairobi_lens"}
    for post in posts:
        assert get_post(db, post.id) == post


def test_get_post_unknown_raises(db: Session) -> None:
    with pytest.raises(PostNotFound):
        get_post(db, "post-does-not-exist")


# --- A2: Model & migration constraints ---


def test_tips_table_rejects_self_and_bad_status(db: Session) -> None:
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    bad_hash = "a" * 64

    # Self-tip rejected
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(
                Tip(
                    id=uuid4(),
                    fan_user_id=fan.id,
                    creator_user_id=fan.id,
                    post_id=list_posts(db)[0].id,
                    source=TipSource.WALLET.value,
                    status=TipStatus.FAILED.value,
                    amount_cents=10_000,
                    idempotency_key="k-self",
                    request_hash=bad_hash,
                )
            )
    db.rollback()

    # Bad status rejected
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(
                Tip(
                    id=uuid4(),
                    fan_user_id=fan.id,
                    creator_user_id=creator.id,
                    post_id=list_posts(db)[0].id,
                    source=TipSource.WALLET.value,
                    status="settled",
                    amount_cents=10_000,
                    idempotency_key="k-status",
                    request_hash=bad_hash,
                )
            )
    db.rollback()

    # Non-whole shilling rejected
    with pytest.raises(IntegrityError):
        with db.begin():
            db.add(
                Tip(
                    id=uuid4(),
                    fan_user_id=fan.id,
                    creator_user_id=creator.id,
                    post_id=list_posts(db)[0].id,
                    source=TipSource.WALLET.value,
                    status=TipStatus.FAILED.value,
                    amount_cents=10_050,
                    idempotency_key="k-cents",
                    request_hash=bad_hash,
                )
            )
    db.rollback()


# --- A3: Wallet tips ---


def test_wallet_tip_confirms_and_moves_money(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 100_000)

    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    amount = 20_000  # KES 200 -> KES 1 (100 cents) fee under default P2P schedule
    quote = quote_p2p(db, sender_user_id=fan.id, amount_cents=amount)
    assert quote.fee_cents == 100

    view = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=amount,
        source=TipSource.WALLET,
        idempotency_key="tip-wallet-1",
    )

    assert view.status is TipStatus.CONFIRMED
    assert view.source is TipSource.WALLET
    assert view.amount_cents == amount
    assert view.fee_cents == quote.fee_cents
    assert view.transfer_id is not None
    assert view.topup_id is None
    assert view.confirmed_at is not None
    assert view.idempotent_replay is False

    assert _balance(db, fan.wallet_account_id) == 100_000 - quote.total_cents
    assert _balance(db, creator.wallet_account_id) == amount
    assert _balance(db, FEES.id) == quote.fee_cents


def test_non_whole_shilling_rejected_before_transfer(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    with pytest.raises((InvalidTip, InvalidAmount)):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=150,
            source=TipSource.WALLET,
            idempotency_key="tip-bad-cents",
        )

    assert db.scalar(select(func.count()).select_from(Transfer)) == 0
    assert db.scalar(select(func.count()).select_from(Tip)) == 0

    with pytest.raises((InvalidTip, InvalidAmount)):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=0,
            source=TipSource.MPESA,
            idempotency_key="tip-zero",
        )
    assert db.scalar(select(func.count()).select_from(Tip)) == 0


def test_tipping_yourself_is_rejected(db: Session) -> None:
    rail = ScriptedRail()
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, creator, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    with pytest.raises(InvalidTip):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=creator.id,
            fan_handle=creator.handle,
            fan_wallet_id=creator.wallet_account_id,
            fan_phone=creator.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.WALLET,
            idempotency_key="tip-self",
        )
    assert db.scalar(select(func.count()).select_from(Tip)) == 0
    assert db.scalar(select(func.count()).select_from(Transfer)) == 0


def test_tipping_unknown_post_or_creator_is_rejected(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")

    with pytest.raises(PostNotFound):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id="no-such-post",
            amount_cents=10_000,
            source=TipSource.WALLET,
            idempotency_key="tip-unknown-post",
        )

    # Valid post, but creator handle is not registered in users
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    with pytest.raises(UserNotFound):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.WALLET,
            idempotency_key="tip-unknown-creator",
        )


def test_insufficient_wallet_balance_is_rejected(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    with pytest.raises(InsufficientFunds):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.WALLET,
            idempotency_key="tip-no-funds",
        )

    failed_tip = db.scalar(select(Tip).where(Tip.idempotency_key == "tip-no-funds"))
    assert failed_tip is not None
    assert failed_tip.status == TipStatus.FAILED.value
    assert failed_tip.failure_reason is not None
    assert failed_tip.transfer_id is None
    assert db.scalar(select(func.count()).select_from(Transfer)) == 0


def test_idempotent_replay_returns_same_tip(db: Session) -> None:
    rail_a = ScriptedRail(name="mock")
    rail_b = ScriptedRail(name="sandbox")
    rails = Rails.of(rail_a, rail_b)
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail_a, fan, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    first = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-replay-1",
    )
    second = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="tip-replay-1",
    )
    assert second.id == first.id
    assert second.idempotent_replay is True
    assert db.scalar(select(func.count()).select_from(Transfer)) == 1

    # Different amount with same key -> 409
    with pytest.raises(IdempotencyConflict):
        create_tip(
            db,
            rails,
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=20_000,
            source=TipSource.WALLET,
            idempotency_key="tip-replay-1",
        )

    # M-PESA tip: different rail with same key -> 409
    mpesa_first = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        rail="mock",
        idempotency_key="tip-mpesa-rail",
    )
    assert mpesa_first.status is TipStatus.PENDING
    with pytest.raises(IdempotencyConflict):
        create_tip(
            db,
            rails,
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.MPESA,
            rail="sandbox",
            idempotency_key="tip-mpesa-rail",
        )


# --- A4: M-PESA tips & settlement ---


def test_mpesa_tip_confirms_after_stk_success_and_query(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="nairobi_lens", phone="+254722555000")
    post = next(p for p in list_posts(db) if p.creator_handle == "nairobi_lens")

    # KES 1,001 -> fee = 200 + round_half_up(100_100 * 50, 10_000) = 701 cents -> total 100_801
    # ceil_to_shilling(100_801) = 100_900 -> remainder 99 cents stays in fan wallet
    amount = 100_100
    quote = quote_p2p(db, sender_user_id=fan.id, amount_cents=amount)
    assert quote.fee_cents == 701
    expected_topup = ceil_to_shilling(quote.total_cents)
    assert expected_topup == 100_900

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=amount,
        source=TipSource.MPESA,
        idempotency_key="tip-mpesa-1",
    )
    assert started.status is TipStatus.PENDING
    assert started.topup_id is not None
    assert started.transfer_id is None
    assert started.fee_cents is None

    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    assert topup.amount_cents == expected_topup

    handle_stk_callback(
        db, rail, _callback(topup.checkout_request_id, shillings=expected_topup // 100)
    )

    confirmed = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
    assert confirmed.status is TipStatus.CONFIRMED
    assert confirmed.transfer_id is not None
    assert confirmed.fee_cents == quote.fee_cents
    assert confirmed.confirmed_at is not None

    assert _balance(db, creator.wallet_account_id) == amount
    assert _balance(db, FEES.id) == quote.fee_cents
    assert _balance(db, fan.wallet_account_id) == expected_topup - quote.total_cents


def test_failed_stk_fails_tip_without_transfer(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-mpesa-fail",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None

    rail.query_result = StkQueryResult(
        checkout_request_id=topup.checkout_request_id,
        processing=False,
        result_code=1032,
        result_desc="Request cancelled by user",
        outcome=None,
    )
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, code=1032, shillings=100))

    failed = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
    assert failed.status is TipStatus.FAILED
    assert failed.transfer_id is None
    assert failed.fee_cents is None
    assert failed.failure_reason is not None
    assert db.scalar(select(func.count()).select_from(Transfer)) == 0
    assert _balance(db, fan.wallet_account_id) == 0
    assert _balance(db, creator.wallet_account_id) == 0


def test_duplicate_stk_callback_applies_tip_transfer_once(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-mpesa-dup",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None

    payload = _callback(topup.checkout_request_id, shillings=100)
    handle_stk_callback(db, rail, payload)
    handle_stk_callback(db, rail, payload)

    for _ in range(3):
        view = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
        assert view.status is TipStatus.CONFIRMED

    assert db.scalar(select(func.count()).select_from(Transfer)) == 1
    assert _balance(db, creator.wallet_account_id) == 10_000


def test_settle_is_safe_to_repeat(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-settle-repeat",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, shillings=100))

    first = settle_tip(db, rails, started.id)
    second = settle_tip(db, rails, started.id)
    assert first.status == TipStatus.CONFIRMED.value
    assert second.status == TipStatus.CONFIRMED.value
    assert first.transfer_id == second.transfer_id
    assert _balance(db, creator.wallet_account_id) == 10_000


def test_settle_leaves_tip_pending_on_insufficient_funds(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    other = register_user(db, handle="baraka", phone="+254733111000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-spent-first",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, shillings=100))

    # Fan spends the credited KES 100 before tip settles
    send(
        db,
        sender_user_id=fan.id,
        sender_handle=fan.handle,
        sender_wallet_id=fan.wallet_account_id,
        to_handle=other.handle,
        amount_cents=10_000,
        idempotency_key="spend-before-settle",
    )

    still_pending = settle_tip(db, rails, started.id)
    assert still_pending.status == TipStatus.PENDING.value
    assert still_pending.transfer_id is None


def test_expired_topup_late_success_still_settles_tip(db: Session) -> None:
    rail = ScriptedRail()
    rail.query_result = StkQueryResult("x", True, None, "busy", None)
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-late-success",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None

    # Expire top-up via settle_tip after timeout? Wait: if a late success callback arrives
    # on an expired top-up before settle_tip runs, resolve_topup credits it and tip confirms.
    from xmoney.payments.topups import resolve_topup

    expired = resolve_topup(db, rail, topup.id, now=topup.created_at + timedelta(seconds=301))
    assert expired.status == "expired"

    rail.query_result = StkQueryResult(topup.checkout_request_id, False, 0, "paid", None)
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, shillings=100))

    confirmed = settle_tip(db, rails, started.id)
    assert confirmed.status == TipStatus.CONFIRMED.value
    assert _balance(db, creator.wallet_account_id) == 10_000


def test_crash_after_claim_pending_wallet_tip_settles_on_poll_once(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    # Simulate a crash right after claiming the pending wallet tip (before send() ran).
    tip_id = uuid4()
    db.rollback()
    with db.begin():
        db.add(
            Tip(
                id=tip_id,
                fan_user_id=fan.id,
                creator_user_id=creator.id,
                post_id=post.id,
                source=TipSource.WALLET.value,
                status=TipStatus.PENDING.value,
                amount_cents=10_000,
                topup_id=None,
                transfer_id=None,
                idempotency_key="tip-crash-wallet",
                request_hash="b" * 64,
            )
        )

    first = get_tip(db, rails, tip_id=tip_id, user_id=fan.id)
    second = get_tip(db, rails, tip_id=tip_id, user_id=fan.id)

    assert first.status is TipStatus.CONFIRMED
    assert first.transfer_id is not None
    assert second.status is TipStatus.CONFIRMED
    assert second.transfer_id == first.transfer_id
    assert db.scalar(select(func.count()).select_from(Transfer)) == 1
    assert _balance(db, creator.wallet_account_id) == 10_000


def test_crash_after_claim_pending_mpesa_tip_resumes_topup_on_poll(db: Session) -> None:
    rail = ScriptedRail(name="scripted")
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    tip_id = uuid4()
    db.rollback()
    with db.begin():
        db.add(
            Tip(
                id=tip_id,
                fan_user_id=fan.id,
                creator_user_id=creator.id,
                post_id=post.id,
                source=TipSource.MPESA.value,
                status=TipStatus.PENDING.value,
                amount_cents=10_000,
                topup_amount_cents=10_000,
                phone_e164=fan.phone_e164,
                provider=rail.name,
                topup_id=None,
                transfer_id=None,
                idempotency_key="tip-crash-mpesa",
                request_hash="c" * 64,
            )
        )

    polled = get_tip(db, rails, tip_id=tip_id, user_id=fan.id)
    assert polled.status is TipStatus.PENDING
    assert polled.topup_id is not None
    assert db.scalar(select(func.count()).select_from(Topup)) == 1


def test_same_key_reused_with_different_source_conflicts_without_side_effect(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 50_000, key="fund-diff-source")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    topups_before = db.scalar(select(func.count()).select_from(Topup))
    assert topups_before is not None

    # Wallet first, then M-PESA with same key -> 409 and no new top-up.
    wallet_tip = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="same-key-wallet-first",
    )
    assert wallet_tip.status is TipStatus.CONFIRMED

    with pytest.raises(IdempotencyConflict):
        create_tip(
            db,
            rails,
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.MPESA,
            idempotency_key="same-key-wallet-first",
        )
    assert db.scalar(select(func.count()).select_from(Topup)) == topups_before

    # M-PESA first, then wallet with same key -> 409 and no new transfer.
    transfers_before = db.scalar(select(func.count()).select_from(Transfer))
    assert transfers_before is not None
    mpesa_tip = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="same-key-mpesa-first",
    )
    assert mpesa_tip.status is TipStatus.PENDING

    with pytest.raises(IdempotencyConflict):
        create_tip(
            db,
            rails,
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.WALLET,
            idempotency_key="same-key-mpesa-first",
        )
    assert db.scalar(select(func.count()).select_from(Transfer)) == transfers_before


def test_failed_mpesa_tip_settles_on_late_credit_once(db: Session) -> None:
    rail = ScriptedRail()
    rail.query_result = StkQueryResult("x", True, None, "busy", None)
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="tip-failed-late-credit",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None

    # 1. Poll after expiry -> top-up expires and tip is marked failed.
    failed = settle_tip(db, rails, started.id, now=topup.created_at + timedelta(seconds=301))
    assert failed.status == TipStatus.FAILED.value
    assert failed.failure_reason is not None
    assert failed.transfer_id is None
    assert db.scalar(select(func.count()).select_from(Transfer)) == 0

    # 2. Late success callback arrives for the expired top-up.
    rail.query_result = StkQueryResult(topup.checkout_request_id, False, 0, "paid", None)
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, shillings=100))

    # 3. Poll again -> tip settles to confirmed, transfer happens exactly once.
    confirmed = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
    again = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
    assert confirmed.status is TipStatus.CONFIRMED
    assert confirmed.transfer_id is not None
    assert confirmed.failure_reason is None
    assert again.status is TipStatus.CONFIRMED
    assert again.transfer_id == confirmed.transfer_id
    assert db.scalar(select(func.count()).select_from(Transfer)) == 1
    assert _balance(db, creator.wallet_account_id) == 10_000


# --- A5: Earnings, HTTP routes, ledger balance ---


def test_creator_earnings_totals_confirmed_tips(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 100_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")

    create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=5_000,
        source=TipSource.WALLET,
        idempotency_key="earn-1",
    )
    create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="earn-2",
    )
    # Pending mpesa tip should NOT be counted in earnings
    create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=20_000,
        source=TipSource.MPESA,
        idempotency_key="earn-pending",
    )

    earnings = creator_earnings(db, creator_user_id=creator.id)
    assert earnings.total_cents == 15_000
    assert earnings.count == 2
    assert len(earnings.recent) == 2
    assert all(line.fan_handle == "amina" for line in earnings.recent)
    assert {line.amount_cents for line in earnings.recent} == {5_000, 10_000}


def test_tips_over_http(
    client: TestClient, sign_up: Callable[..., dict[str, Any]], db: Session
) -> None:
    rail = ScriptedRail(name="mock")
    from xmoney.main import app
    from xmoney.payments.deps import get_rails

    app.dependency_overrides[get_rails] = lambda: Rails.of(rail)
    try:
        creator_info = sign_up("shiku_cooks", "+254711444000")
        fan_info = sign_up("amina", "+254712345000")
        fan_rec = lookup_handle(db, "amina")
        _fund_wallet(
            db,
            rail,
            RegisteredUser(
                id=fan_rec.user_id,
                handle=fan_rec.handle,
                phone_e164="+254712345000",
                wallet_account_id=fan_rec.wallet_account_id,
                created_at=list_posts(db)[0].posted_at,
            ),
            50_000,
        )

        # GET /v1/feed
        feed_resp = client.get("/v1/feed")
        assert feed_resp.status_code == 200, feed_resp.text
        posts = feed_resp.json()["posts"]
        assert len(posts) == 4
        post_id = next(p["id"] for p in posts if p["creator_handle"] == "shiku_cooks")

        # POST /v1/tips -> 201
        created = client.post(
            "/v1/tips",
            json={"post_id": post_id, "amount_cents": 10_000, "source": "wallet"},
            headers={"Idempotency-Key": "http-tip-1"},
        )
        assert created.status_code == 201, created.text
        tip_data = created.json()
        assert tip_data["status"] == "confirmed"
        assert tip_data["idempotent_replay"] is False
        assert tip_data["creator_handle"] == "shiku_cooks"
        assert tip_data["fan_handle"] == "amina"

        # Replay with same Idempotency-Key -> 200
        replay = client.post(
            "/v1/tips",
            json={"post_id": post_id, "amount_cents": 10_000, "source": "wallet"},
            headers={"Idempotency-Key": "http-tip-1"},
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["id"] == tip_data["id"]
        assert replay.json()["idempotent_replay"] is True

        # Different body with same key -> 409
        conflict = client.post(
            "/v1/tips",
            json={"post_id": post_id, "amount_cents": 20_000, "source": "wallet"},
            headers={"Idempotency-Key": "http-tip-1"},
        )
        assert conflict.status_code == 409

        # GET /v1/tips/{id} as fan
        fetched = client.get(f"/v1/tips/{tip_data['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["id"] == tip_data["id"]

        # GET /v1/tips/{id} as third party -> 404
        with TestClient(app) as other:
            sign_up("baraka", "+254733111000", http=other)
            hidden = other.get(f"/v1/tips/{tip_data['id']}")
            assert hidden.status_code == 404
            assert hidden.json()["error"] == TipNotFound.code

        # GET /v1/creator/earnings as fan (0) vs creator (10_000)
        fan_earnings = client.get("/v1/creator/earnings")
        assert fan_earnings.status_code == 200
        assert fan_earnings.json()["total_cents"] == 0
        assert fan_earnings.json()["count"] == 0

        with TestClient(app) as creator_http:
            challenge = creator_http.post(
                "/v1/auth/sign-in", json={"phone": "+254711444000", "pin": "2580"}
            )
            inbox = creator_http.get("/v1/sandbox/inbox", params={"phone": "+254711444000"}).json()
            import re

            code = re.search(r"code is (\d{6})", inbox[0]["body"])
            assert code is not None
            verify = creator_http.post(
                "/v1/auth/verify",
                json={"challenge_id": challenge.json()["challenge_id"], "code": code.group(1)},
            )
            assert verify.status_code == 200
            earnings_resp = creator_http.get("/v1/creator/earnings")
            assert earnings_resp.status_code == 200
            assert earnings_resp.json()["total_cents"] == 10_000
            assert earnings_resp.json()["count"] == 1
            assert earnings_resp.json()["recent"][0]["fan_handle"] == "amina"
            # Creator can also view the tip
            as_creator = creator_http.get(f"/v1/tips/{tip_data['id']}")
            assert as_creator.status_code == 200

        assert creator_info["handle"] == "shiku_cooks"
        assert fan_info["handle"] == "amina"
    finally:
        app.dependency_overrides.pop(get_rails, None)


def test_ledger_stays_balanced_after_tips(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    register_user(db, handle="nairobi_lens", phone="+254722555000")
    _fund_wallet(db, rail, fan, 50_000)

    posts = list_posts(db)
    p_shiku = next(p for p in posts if p.creator_handle == "shiku_cooks")
    p_lens = next(p for p in posts if p.creator_handle == "nairobi_lens")

    create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=p_shiku.id,
        amount_cents=20_000,
        source=TipSource.WALLET,
        idempotency_key="bal-wallet",
    )

    mpesa_tip = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=p_lens.id,
        amount_cents=15_000,
        source=TipSource.MPESA,
        idempotency_key="bal-mpesa",
    )
    assert mpesa_tip.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, mpesa_tip.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(
        db,
        rail,
        _callback(
            topup.checkout_request_id,
            shillings=topup.amount_cents // 100,
            receipt="SBOXTIP0002",
        ),
    )
    confirmed = get_tip(db, rails, tip_id=mpesa_tip.id, user_id=fan.id)
    assert confirmed.status is TipStatus.CONFIRMED

    db.rollback()
    debits, credits = trial_totals(db)
    assert debits > 0
    assert debits == credits


# --- A6: Demo seed ---


def test_demo_seed_includes_creators(db: Session) -> None:
    assert seed(db) is True
    shiku = lookup_handle(db, "shiku_cooks")
    lens = lookup_handle(db, "nairobi_lens")
    assert _balance(db, shiku.wallet_account_id) > 0
    assert _balance(db, lens.wallet_account_id) > 0
    assert creator_earnings(db, creator_user_id=shiku.user_id).count >= 1
    assert creator_earnings(db, creator_user_id=lens.user_id).count >= 1


def test_get_feed_needs_no_sign_in_and_keeps_current_shape(client: TestClient) -> None:
    response = client.get("/v1/feed")
    assert response.status_code == 200, response.text
    posts = response.json()["posts"]
    assert len(posts) == 4
    for post in posts:
        assert set(post) >= {"id", "creator_handle", "caption", "posted_at"}
        assert post["id"]
        assert post["creator_handle"]
        assert post["caption"]
        assert post["posted_at"]


def test_following_feed_requires_sign_in(client: TestClient) -> None:
    response = client.get("/v1/feed", params={"tab": "following"})
    assert response.status_code == 401
    assert response.json()["error"] == "not_authenticated"


def test_retry_same_idempotency_key_never_tips_twice(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    first = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="retry-once",
        message="Asante",
    )
    second = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="retry-once",
        message="Asante",
    )
    assert second.id == first.id
    assert second.idempotent_replay is True
    assert db.scalar(select(func.count()).select_from(Tip)) == 1
    assert db.scalar(select(func.count()).select_from(Transfer)) == 1
    assert _balance(db, creator.wallet_account_id) == 10_000


def test_old_tip_request_without_message_still_matches_idempotency_key(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    first = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="old-key",
    )
    stored = db.get(Tip, first.id)
    assert stored is not None
    old_payload = {
        "amount_cents": 10_000,
        "phone": None,
        "post_id": post.id,
        "rail": None,
        "source": "wallet",
    }
    old_hash = hashlib.sha256(
        json.dumps(old_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert stored.request_hash == old_hash
    replay = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="old-key",
    )
    assert replay.id == first.id
    assert replay.idempotent_replay is True


def test_retry_after_post_hidden_still_replays(db: Session) -> None:
    rail = ScriptedRail()
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    _fund_wallet(db, rail, fan, 50_000)
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    first = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="hide-then-retry",
    )
    db.rollback()
    with db.begin():
        row = db.get(Post, post.id)
        assert row is not None
        row.hidden_at = datetime.now(UTC)
    replay = create_tip(
        db,
        Rails.of(rail),
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.WALLET,
        idempotency_key="hide-then-retry",
    )
    assert replay.id == first.id
    assert replay.idempotent_replay is True
    with pytest.raises(PostNotFound):
        create_tip(
            db,
            Rails.of(rail),
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.WALLET,
            idempotency_key="new-after-hide",
        )


def test_hidden_post_refuses_new_tips_but_started_tip_settles(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    creator = register_user(db, handle="shiku_cooks", phone="+254711444000")
    post = next(p for p in list_posts(db) if p.creator_handle == "shiku_cooks")
    started = create_tip(
        db,
        rails,
        fan_user_id=fan.id,
        fan_handle=fan.handle,
        fan_wallet_id=fan.wallet_account_id,
        fan_phone=fan.phone_e164,
        post_id=post.id,
        amount_cents=10_000,
        source=TipSource.MPESA,
        idempotency_key="started-before-hide",
    )
    assert started.status is TipStatus.PENDING
    db.rollback()
    with db.begin():
        row = db.get(Post, post.id)
        assert row is not None
        row.hidden_at = datetime.now(UTC)
    with pytest.raises(PostNotFound):
        create_tip(
            db,
            rails,
            fan_user_id=fan.id,
            fan_handle=fan.handle,
            fan_wallet_id=fan.wallet_account_id,
            fan_phone=fan.phone_e164,
            post_id=post.id,
            amount_cents=10_000,
            source=TipSource.MPESA,
            idempotency_key="new-after-hide",
        )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(
        db, rail, _callback(topup.checkout_request_id, shillings=topup.amount_cents // 100)
    )
    settled = get_tip(db, rails, tip_id=started.id, user_id=fan.id)
    assert settled.status is TipStatus.CONFIRMED
    assert _balance(db, creator.wallet_account_id) == 10_000


def test_tip_visitor_created_visible_post(
    client: TestClient, sign_up: Callable[..., dict[str, Any]], db: Session
) -> None:
    rail = ScriptedRail(name="mock")
    from xmoney.main import app
    from xmoney.payments.deps import get_rails

    app.dependency_overrides[get_rails] = lambda: Rails.of(rail)
    try:
        sign_up("visitor", "+254799000111")
        created = client.post("/v1/posts", json={"caption": "Visitor ugali."})
        assert created.status_code == 201, created.text
        post_id = created.json()["id"]
        with TestClient(app) as fan_http:
            sign_up("amina", "+254712345000", http=fan_http)
            fan_rec = lookup_handle(db, "amina")
            _fund_wallet(
                db,
                rail,
                RegisteredUser(
                    id=fan_rec.user_id,
                    handle=fan_rec.handle,
                    phone_e164="+254712345000",
                    wallet_account_id=fan_rec.wallet_account_id,
                    created_at=list_posts(db)[0].posted_at,
                ),
                50_000,
            )
            tipped = fan_http.post(
                "/v1/tips",
                json={"post_id": post_id, "amount_cents": 10_000, "source": "wallet"},
                headers={"Idempotency-Key": "tip-visitor-post"},
            )
            assert tipped.status_code == 201, tipped.text
            assert tipped.json()["creator_handle"] == "visitor"
            assert tipped.json()["status"] == "confirmed"
    finally:
        app.dependency_overrides.pop(get_rails, None)


def test_message_longer_than_140_is_rejected(
    client: TestClient, sign_up: Callable[..., dict[str, Any]]
) -> None:
    sign_up("shiku_cooks", "+254711444000")
    sign_up("amina", "+254712345000")
    response = client.post(
        "/v1/tips",
        json={
            "post_id": "post_shiku_pilau",
            "amount_cents": 10_000,
            "source": "wallet",
            "message": "x" * 141,
        },
        headers={"Idempotency-Key": "too-long"},
    )
    assert response.status_code == 422
