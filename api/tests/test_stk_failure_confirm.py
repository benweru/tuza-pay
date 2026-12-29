"""STK failures are confirmed with STK Query before a top-up becomes failed."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from xmoney.config import get_settings
from xmoney.errors import ProviderError
from xmoney.identity.service import register_user
from xmoney.payments.daraja import DarajaHttpProvider
from xmoney.payments.daraja_mock import DarajaMockState, create_daraja_mock_app
from xmoney.payments.deps import Rails
from xmoney.payments.jobs import send_due
from xmoney.payments.models import Topup
from xmoney.payments.provider import Outcome, StkQueryResult
from xmoney.payments.topups import handle_stk_callback, resolve_stale_topups, resolve_topup
from xmoney.recon.models import BreakKind, ReconBreak
from xmoney.recon.service import run_recon
from xmoney.tips.feed import list_posts
from xmoney.tips.models import TipSource, TipStatus
from xmoney.tips.service import create_tip, settle_tip

if TYPE_CHECKING:
    from tests.topup_helpers import (
        AMOUNT,
        ScriptedRail,
        _callback,
        _dispositions,
        _entries,
        _later,
        _start,
        _user,
        _wallet,
    )
else:
    from topup_helpers import (
        AMOUNT,
        ScriptedRail,
        _callback,
        _dispositions,
        _entries,
        _later,
        _start,
        _user,
        _wallet,
    )


@pytest.fixture
def rail() -> Iterator[tuple[DarajaMockState, DarajaHttpProvider]]:
    state = DarajaMockState()
    mock = TestClient(create_daraja_mock_app(state))
    provider = DarajaHttpProvider(
        base_url="http://testserver",
        consumer_key="sandbox",
        consumer_secret="sandbox",
        shortcode="174379",
        passkey="sandbox-passkey",
        client=mock,
    )
    try:
        yield state, provider
    finally:
        mock.close()


def test_a_forged_failure_callback_with_the_correct_token_does_not_fail_a_paid_topup(
    db: Session,
) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None

    disposition = handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))

    assert disposition.value == "recorded"
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "succeeded"
    assert _wallet(db, user) == AMOUNT
    assert _entries(db) == 1


@pytest.mark.parametrize("code", [1032, 1037, 2001, 1])
def test_a_genuine_failure_callback_fails_only_after_stk_query_confirms(
    db: Session, code: int
) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=code,
        result_desc=f"definitive failure {code}",
        outcome=None,
    )
    queries_before = rail.queries

    disposition = handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=code))

    assert disposition.value == "recorded"
    assert rail.queries == queries_before + 1
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "failed"
    assert topup.result_code == code
    assert _wallet(db, user) == 0
    assert _entries(db) == 0


def test_a_failure_callback_while_query_is_processing_stays_pending(db: Session) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )

    disposition = handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))

    assert disposition.value == "recorded"
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "pending"
    assert _entries(db) == 0


@pytest.mark.parametrize(
    "error",
    [
        ProviderError("Daraja unavailable", status_code=503),
        httpx.ConnectError("connection refused"),
    ],
)
def test_a_failure_callback_when_query_errors_stays_pending(db: Session, error: Exception) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_error = error

    disposition = handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))

    assert disposition.value == "recorded"
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "pending"
    assert _entries(db) == 0


@pytest.mark.parametrize("code", [1019, 4999])
def test_an_unknown_query_code_stays_pending(db: Session, code: int) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=code,
        result_desc=f"ambiguous code {code}",
        outcome=None,
    )

    disposition = handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))

    assert disposition.value == "recorded"
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "pending"
    assert _entries(db) == 0


def test_a_duplicate_failure_callback_is_a_duplicate(db: Session) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )
    payload = _callback(view.checkout_request_id, code=1032)

    handle_stk_callback(db, rail, payload)
    handle_stk_callback(db, rail, payload)

    assert _dispositions(db) == ["recorded", "duplicate"]


@pytest.mark.parametrize(("code", "expected_status"), [(0, "succeeded"), (2001, "failed")])
def test_a_silent_topup_is_resolved_by_the_stale_resolver(
    db: Session, code: int, expected_status: str
) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=code,
        result_desc="ok" if code == 0 else "wrong PIN",
        outcome=None,
    )
    settings = get_settings()

    changed = resolve_stale_topups(
        db, Rails.of(rail), now=_later(db, view.id, settings.stk_query_after_seconds)
    )

    assert changed == 1
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == expected_status


def test_a_silent_topup_is_not_queried_before_the_timeout(db: Session) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    settings = get_settings()

    changed = resolve_stale_topups(
        db, Rails.of(rail), now=_later(db, view.id, settings.stk_query_after_seconds - 1)
    )

    assert changed == 0
    assert rail.queries == 0
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "pending"


def test_a_recorded_failure_with_no_query_answer_expires_after_max_age(db: Session) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )
    handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))
    settings = get_settings()

    resolved = resolve_topup(
        db, rail, view.id, now=_later(db, view.id, settings.stk_expire_after_seconds)
    )

    assert resolved.status == "expired"
    assert resolved.result_desc == "No answer from M-PESA before the top-up expired"


def test_an_expired_topup_with_a_recorded_failure_is_credited_if_query_says_paid(
    db: Session,
) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )
    handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))
    settings = get_settings()
    expired = resolve_topup(
        db, rail, view.id, now=_later(db, view.id, settings.stk_expire_after_seconds)
    )
    assert expired.status == "expired"

    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=0,
        result_desc="The service request is processed successfully.",
        outcome=Outcome.SUCCESS,
    )
    resolved = resolve_topup(
        db,
        rail,
        view.id,
        now=_later(
            db,
            view.id,
            settings.stk_expire_after_seconds + settings.stk_query_interval_seconds + 1,
        ),
    )

    assert resolved.status == "succeeded"
    assert _wallet(db, user) == AMOUNT
    assert _entries(db) == 1


def test_an_expired_topup_with_a_definitive_failure_query_stays_expired(db: Session) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )
    handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))
    settings = get_settings()
    expired = resolve_topup(
        db, rail, view.id, now=_later(db, view.id, settings.stk_expire_after_seconds)
    )
    assert expired.status == "expired"

    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=1032,
        result_desc="Request cancelled by user",
        outcome=Outcome.CANCELLED,
    )
    resolved = resolve_topup(
        db,
        rail,
        view.id,
        now=_later(
            db,
            view.id,
            settings.stk_expire_after_seconds + settings.stk_query_interval_seconds + 1,
        ),
    )

    assert resolved.status == "expired"
    assert resolved.result_desc == "No answer from M-PESA before the top-up expired"
    assert _entries(db) == 0


def test_paid_query_credits_when_topup_expires_while_query_is_in_flight(
    db: Session, engine: Engine
) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    settings = get_settings()
    expire_at = _later(db, view.id, settings.stk_expire_after_seconds)
    poll_at = _later(db, view.id, settings.stk_query_after_seconds)

    def expire_in_other_session(checkout_id: str) -> None:
        other_rail = ScriptedRail()
        other_rail.query_result = StkQueryResult(
            checkout_request_id=checkout_id,
            processing=True,
            result_code=None,
            result_desc="The transaction is being processed",
            outcome=None,
        )
        with Session(engine) as other:
            expired = resolve_topup(other, other_rail, view.id, now=expire_at)
            assert expired.status == "expired"

    rail.before_query_returns = expire_in_other_session
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=0,
        result_desc="The service request is processed successfully.",
        outcome=Outcome.SUCCESS,
    )

    resolved = resolve_topup(db, rail, view.id, now=poll_at)

    assert resolved.status == "succeeded"
    assert _wallet(db, user) == AMOUNT
    assert _entries(db) == 1


@pytest.mark.parametrize(
    "query_error",
    [None, ProviderError("Daraja unavailable", status_code=503)],
)
def test_success_callback_recorded_during_in_flight_poll_prevents_expiry(
    db: Session, engine: Engine, query_error: Exception | None
) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    settings = get_settings()
    expire_at = _later(db, view.id, settings.stk_expire_after_seconds)

    def record_success_in_other_session(checkout_id: str) -> None:
        other_rail = ScriptedRail()
        other_rail.query_result = StkQueryResult(
            checkout_request_id=checkout_id,
            processing=True,
            result_code=None,
            result_desc="The transaction is being processed",
            outcome=None,
        )
        with Session(engine) as other:
            disposition = handle_stk_callback(
                other, other_rail, _callback(checkout_id, code=0), now=expire_at
            )
            assert disposition.value == "recorded"

    rail.before_query_returns = record_success_in_other_session
    rail.query_error = query_error
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )

    resolved = resolve_topup(db, rail, view.id, now=expire_at)

    assert resolved.status == "pending"
    assert _entries(db) == 0


def test_recon_flags_an_expired_topup_that_query_says_is_paid(db: Session) -> None:
    rail = ScriptedRail()
    user = _user(db)
    view = _start(db, rail, user)
    assert view.checkout_request_id is not None
    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )
    handle_stk_callback(db, rail, _callback(view.checkout_request_id, code=1032))
    settings = get_settings()
    expired = resolve_topup(
        db, rail, view.id, now=_later(db, view.id, settings.stk_expire_after_seconds)
    )
    assert expired.status == "expired"

    rail.query_result = StkQueryResult(
        checkout_request_id=view.checkout_request_id,
        processing=False,
        result_code=0,
        result_desc="The service request is processed successfully.",
        outcome=Outcome.SUCCESS,
    )
    report = run_recon(db, Rails.of(rail))

    assert BreakKind.MISSING_ON_LEDGER.value in report.kinds
    rows = db.scalars(
        select(ReconBreak).where(
            ReconBreak.run_id == report.run_id,
            ReconBreak.subject_id == view.id,
            ReconBreak.kind == BreakKind.MISSING_ON_LEDGER.value,
        )
    ).all()
    assert len(rows) == 1


def test_concurrent_duplicate_failure_callbacks_record_once_and_fail_once(
    engine: Engine, rail: tuple[DarajaMockState, DarajaHttpProvider]
) -> None:
    state, provider = rail
    with Session(engine) as session:
        user = _user(session, "+254712345032")
        view = _start(session, provider, user)
    [attempt] = state.attempts
    workers = 6
    barrier = threading.Barrier(workers)

    def deliver(_: int) -> str:
        barrier.wait(timeout=5)
        with Session(engine) as session:
            return handle_stk_callback(session, provider, attempt.payload).value

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(deliver, range(workers)))

    assert results.count("recorded") == 1
    assert results.count("duplicate") == workers - 1
    with Session(engine) as session:
        topup = session.get(Topup, view.id, populate_existing=True)
        assert topup is not None
        assert topup.status == "failed"
        assert topup.result_code == 1032
        assert _entries(session) == 0


def test_mock_query_is_processing_until_completes_at_then_returns_the_failure_code(
    db: Session, rail: tuple[DarajaMockState, DarajaHttpProvider]
) -> None:
    state, provider = rail
    user = _user(db, "+254712345032")
    view = _start(db, provider, user)
    assert view.checkout_request_id is not None

    record = state.records_by_checkout[view.checkout_request_id]
    record.completes_at = time.monotonic() + 10
    early = provider.stk_query(view.checkout_request_id)
    assert early.processing is True

    record.completes_at = time.monotonic() - 1
    final = provider.stk_query(view.checkout_request_id)
    assert final.processing is False
    assert final.result_code == 1032


def test_mock_callback_says_cancelled_but_query_says_paid_credits_once(
    db: Session, rail: tuple[DarajaMockState, DarajaHttpProvider]
) -> None:
    state, provider = rail
    user = _user(db, "+254712345098")
    view = _start(db, provider, user)
    [attempt] = state.attempts
    body: Any = attempt.payload["Body"]
    assert body["stkCallback"]["ResultCode"] == 1032

    handle_stk_callback(db, provider, attempt.payload)
    handle_stk_callback(db, provider, attempt.payload)

    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None
    assert topup.status == "succeeded"
    assert _wallet(db, user) == AMOUNT
    assert _entries(db) == 1


def test_a_tip_stays_pending_while_its_topup_failure_is_unconfirmed(db: Session) -> None:
    rail = ScriptedRail()
    rails = Rails.of(rail)
    fan = register_user(db, handle="amina", phone="+254712345000")
    register_user(db, handle="shiku_cooks", phone="+254711444000")
    from xmoney.social.seed import insert_seed_posts

    insert_seed_posts(db)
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
        idempotency_key="tip-unconfirmed-fail",
    )
    assert started.topup_id is not None
    send_due(db, rail)
    topup = db.get(Topup, started.topup_id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None

    rail.query_result = StkQueryResult(
        checkout_request_id=topup.checkout_request_id,
        processing=True,
        result_code=None,
        result_desc="The transaction is being processed",
        outcome=None,
    )
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, code=1032, shillings=100))

    still_pending = settle_tip(db, rails, started.id)
    assert still_pending.status == TipStatus.PENDING.value

    rail.query_result = StkQueryResult(
        checkout_request_id=topup.checkout_request_id,
        processing=False,
        result_code=1032,
        result_desc="Request cancelled by user",
        outcome=Outcome.CANCELLED,
    )
    settings = get_settings()
    failed = settle_tip(
        db,
        rails,
        started.id,
        now=_later(db, topup.id, settings.stk_query_interval_seconds + 1),
    )
    assert failed.status == TipStatus.FAILED.value
