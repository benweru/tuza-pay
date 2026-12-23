"""The mock's own payment records survive a restart, so recon has a real second side."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from xmoney.demo import reset, seed
from xmoney.errors import IdempotencyConflict
from xmoney.payments.daraja import DarajaHttpProvider
from xmoney.payments.daraja_mock import DarajaMockState, create_daraja_mock_app
from xmoney.payments.deps import Rails
from xmoney.payments.mock_store import MockPaymentStore
from xmoney.payments.models import MockPayment
from xmoney.payments.provider import Outcome, StkPushRequest
from xmoney.recon.models import BreakKind, ReconBreak, ReconRun
from xmoney.recon.service import run_recon

Boot = Callable[[], DarajaHttpProvider]


@pytest.fixture
def boot(engine: Engine) -> Iterator[Boot]:
    """Start a mock process with empty memory. Calling it again is a restart."""
    clients: list[TestClient] = []

    def _boot() -> DarajaHttpProvider:
        store = MockPaymentStore(lambda: Session(engine))
        mock = TestClient(create_daraja_mock_app(DarajaMockState(store=store)))
        clients.append(mock)
        return DarajaHttpProvider(
            name="mock",
            base_url="http://testserver",
            consumer_key="sandbox",
            consumer_secret="sandbox",
            shortcode="174379",
            passkey="sandbox-passkey",
            client=mock,
        )

    yield _boot
    for client in clients:
        client.close()


def _push(
    *, phone: str = "+254712345000", key: str = "topup:1", cents: int = 10_000
) -> StkPushRequest:
    return StkPushRequest(
        phone_e164=phone,
        amount_cents=cents,
        account_reference="TuzaPay",
        description="Top up",
        callback_url="http://127.0.0.1:9/callback",
        idempotency_key=key,
    )


def test_a_payment_survives_a_restart(boot: Boot) -> None:
    accepted = boot().stk_push(_push())
    restarted = boot()
    assert restarted.stk_query(accepted.checkout_request_id).outcome is Outcome.SUCCESS
    [row] = restarted.list_settlement()
    assert row.checkout_request_id == accepted.checkout_request_id
    assert row.amount_cents == 10_000
    assert row.callback_delivered is True


def test_a_cancelled_and_a_dropped_push_survive_a_restart(boot: Boot) -> None:
    before = boot()
    cancelled = before.stk_push(_push(phone="+254712345032", key="topup:cancelled"))
    dropped = before.stk_push(_push(phone="+254712345099", key="topup:dropped"))
    after = boot()
    assert after.stk_query(cancelled.checkout_request_id).outcome is Outcome.CANCELLED
    [row] = after.list_settlement()
    assert row.checkout_request_id == dropped.checkout_request_id
    assert row.callback_delivered is False


def test_a_retry_after_a_restart_is_the_same_payment(boot: Boot, db: Session) -> None:
    first = boot().stk_push(_push())
    second = boot().stk_push(_push())
    assert second.checkout_request_id == first.checkout_request_id
    assert db.scalar(select(func.count()).select_from(MockPayment)) == 1
    with pytest.raises(IdempotencyConflict):
        boot().stk_push(_push(cents=20_000))


def test_an_unfinished_payment_is_still_processing_after_a_restart(boot: Boot, db: Session) -> None:
    accepted = boot().stk_push(_push())
    row = db.scalars(select(MockPayment)).one()
    row.completes_at = datetime.now(UTC) + timedelta(minutes=1)
    db.commit()
    restarted = boot()
    assert restarted.stk_query(accepted.checkout_request_id).processing is True
    assert restarted.list_settlement() == []


def test_the_seed_reconciles_against_the_rail(boot: Boot, db: Session) -> None:
    seed(db)
    assert len(boot().list_settlement()) == 4
    assert run_recon(db, Rails.of(boot())).kinds == ()


def test_recon_still_catches_each_side_missing_a_payment(boot: Boot, db: Session) -> None:
    seed(db)
    seeded = db.scalars(select(MockPayment.checkout_request_id)).first()
    db.execute(delete(MockPayment).where(MockPayment.checkout_request_id == seeded))
    db.commit()
    boot().stk_push(_push(key="topup:never-recorded"))
    report = run_recon(db, Rails.of(boot()))
    assert sorted(report.kinds) == [
        BreakKind.MISSING_ON_LEDGER.value,
        BreakKind.MISSING_ON_RAIL.value,
    ]


def test_reset_clears_payments_and_keeps_recent_recon_runs(boot: Boot, db: Session) -> None:
    seed(db)
    boot().stk_push(_push(key="topup:visitor"))
    kept = run_recon(db, Rails.of(boot()))
    old = run_recon(db, Rails.of(boot()))
    stale = db.get(ReconRun, old.run_id)
    assert stale is not None
    stale.started_at = datetime.now(UTC) - timedelta(days=31)
    db.commit()

    reset(db)

    db.expire_all()
    assert db.scalars(select(ReconRun.id)).all() == [kept.run_id]
    assert db.scalars(select(ReconBreak.run_id)).all() == [kept.run_id]
    assert run_recon(db, Rails.of(boot())).kinds == ()
