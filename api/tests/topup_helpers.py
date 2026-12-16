"""Shared helpers for STK top-up tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from xmoney.identity.service import RegisteredUser, register_user
from xmoney.ledger.models import JournalEntry
from xmoney.ledger.service import get_balance
from xmoney.payments.daraja import parse_stk_callback
from xmoney.payments.jobs import send_due
from xmoney.payments.models import StkCallbackLog, Topup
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
from xmoney.payments.topups import TopupView, start_topup

AMOUNT = 50_000


class ScriptedRail:
    """A rail whose push, query, and errors are set by the test."""

    name = "scripted"

    def __init__(self) -> None:
        self.push_error: Exception | None = None
        self.query_error: Exception | None = None
        self.query_result: StkQueryResult | None = StkQueryResult(
            checkout_request_id="",
            processing=False,
            result_code=0,
            result_desc="The service request is processed successfully.",
            outcome=None,
        )
        self.before_push_returns: Callable[[StkPushAccepted], None] | None = None
        self.before_query_returns: Callable[[str], None] | None = None
        self.pushes = 0
        self.queries = 0

    def obtain_token(self) -> AccessToken:
        return AccessToken(token="scripted", expires_in=3599)

    def stk_push(self, request: StkPushRequest) -> StkPushAccepted:
        self.pushes += 1
        err = self.push_error
        if err is not None:
            raise err
        accepted = StkPushAccepted(
            merchant_request_id="m-1",
            checkout_request_id=f"ws_CO_{request.idempotency_key.split(':')[1][:12]}",
            response_code="0",
            response_description="Success. Request accepted for processing",
            customer_message="Success. Request accepted for processing",
        )
        if self.before_push_returns is not None:
            self.before_push_returns(accepted)
        return accepted

    def stk_query(self, checkout_request_id: str) -> StkQueryResult:
        self.queries += 1
        if self.before_query_returns is not None:
            self.before_query_returns(checkout_request_id)
        err = self.query_error
        if err is not None:
            raise err
        assert self.query_result is not None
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
    checkout: str, *, code: int = 0, shillings: int = AMOUNT // 100, receipt: str = "SBOXTEST0001"
) -> dict[str, Any]:
    callback: dict[str, Any] = {
        "MerchantRequestID": "m-1",
        "CheckoutRequestID": checkout,
        "ResultCode": code,
        "ResultDesc": "ok" if code == 0 else "not paid",
    }
    if code == 0:
        callback["CallbackMetadata"] = {
            "Item": [
                {"Name": "Amount", "Value": shillings},
                {"Name": "MpesaReceiptNumber", "Value": receipt},
                {"Name": "PhoneNumber", "Value": 254712345678},
            ]
        }
    return {"Body": {"stkCallback": callback}}


def _user(db: Session, phone: str = "+254712345678") -> RegisteredUser:
    return register_user(db, handle="amina", phone=phone)


def _start(db: Session, provider: Any, user: RegisteredUser, *, key: str = "k1") -> TopupView:
    view = start_topup(
        db,
        provider,
        user_id=user.id,
        wallet_account_id=user.wallet_account_id,
        phone=user.phone_e164,
        amount_cents=AMOUNT,
        idempotency_key=key,
    )
    send_due(db, provider)
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    return start_topup(
        db,
        provider,
        user_id=user.id,
        wallet_account_id=user.wallet_account_id,
        phone=user.phone_e164,
        amount_cents=AMOUNT,
        idempotency_key=key,
    )


def _wallet(db: Session, user: RegisteredUser) -> int:
    db.rollback()
    return get_balance(db, user.wallet_account_id).balance_cents


def _dispositions(db: Session) -> list[str]:
    db.rollback()
    return list(
        db.scalars(select(StkCallbackLog.disposition).order_by(StkCallbackLog.received_at)).all()
    )


def _entries(db: Session) -> int:
    db.rollback()
    return db.scalar(select(func.count()).select_from(JournalEntry)) or 0


def _later(db: Session, topup_id: UUID, seconds: int) -> datetime:
    created = db.get(Topup, topup_id, populate_existing=True)
    assert created is not None
    return created.created_at + timedelta(seconds=seconds)
