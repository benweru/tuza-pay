"""The demo seed and the nightly reset."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from xmoney.demo import DEMO_USERS, main, reset, seed
from xmoney.errors import InvalidCredentials
from xmoney.history.service import wallet_history
from xmoney.identity.models import User
from xmoney.identity.service import lookup_handle, register_user
from xmoney.ledger.service import get_balance
from xmoney.payments.models import Topup
from xmoney.social.models import Comment, Follow, Post, Profile
from xmoney.social.seed import seed_social
from xmoney.tips.models import Tip

if TYPE_CHECKING:
    from tests.topup_helpers import ScriptedRail, _callback
else:
    from topup_helpers import ScriptedRail, _callback


def _balances(db: Session) -> dict[str, int]:
    db.rollback()
    found = {}
    for demo in DEMO_USERS:
        record = lookup_handle(db, demo.handle)
        found[demo.handle] = get_balance(db, record.wallet_account_id).balance_cents
    return found


def test_seed_adds_three_wallets_with_history(db: Session) -> None:
    assert seed(db) is True
    assert _balances(db) == {
        "amina": 2_036_00,
        "baraka": 2_742_00,
        "wanjiku": 5_899_00,
        "shiku_cooks": 100_00,
        "nairobi_lens": 200_00,
    }

    topups = db.scalars(select(Topup)).all()
    assert len(topups) == 4
    assert {t.status for t in topups} == {"succeeded"}
    assert {t.provider for t in topups} == {"mock"}
    assert all(t.mpesa_receipt_number and t.mpesa_receipt_number.startswith("SBOX") for t in topups)

    amina = lookup_handle(db, "amina")
    page = wallet_history(
        db, user_id=amina.user_id, wallet_account_id=amina.wallet_account_id, limit=10
    )
    kinds = [item.kind.value for item in page.items]
    assert kinds == [
        "transfer_out",
        "transfer_out",
        "cashout",
        "transfer_out",
        "transfer_in",
        "transfer_out",
        "topup",
    ]


def test_seed_runs_once(db: Session) -> None:
    assert seed(db) is True
    assert seed(db) is False
    assert db.scalar(select(func.count()).select_from(User)) == 5


def test_seed_wallets_cannot_sign_in_without_a_seed_pin(client, db: Session) -> None:
    seed(db)
    response = client.post("/v1/auth/sign-in", json={"phone": "+254712345000", "pin": "2580"})
    assert response.status_code == 401
    assert response.json()["error"] == InvalidCredentials.code


def test_a_seed_pin_lets_the_owner_sign_in(
    client, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_SEED_PIN", "2580")
    seed(db)
    response = client.post("/v1/auth/sign-in", json={"phone": "+254712345000", "pin": "2580"})
    assert response.status_code == 200, response.text


def test_reset_removes_visitors_and_restores_the_seed(db: Session) -> None:
    seed(db)
    register_user(db, handle="visitor", phone="+254799000111")
    reset(db)
    handles = set(db.scalars(select(User.handle)).all())
    assert handles == {demo.handle for demo in DEMO_USERS}
    assert _balances(db) == {
        "amina": 2_036_00,
        "baraka": 2_742_00,
        "wanjiku": 5_899_00,
        "shiku_cooks": 100_00,
        "nairobi_lens": 200_00,
    }


def test_reset_needs_confirmation(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["reset"])
    assert exit_info.value.code == 2
    assert "pass --yes" in capsys.readouterr().err


def test_the_command_seeds_and_resets(db: Session) -> None:
    main(["seed"])
    main(["seed"])
    main(["reset", "--yes"])
    db.rollback()
    assert db.scalar(select(func.count()).select_from(User)) == 5


def test_demo_sign_in_seeds_and_opens_a_session_for_amina(client) -> None:
    response = client.post("/v1/auth/demo-sign-in", json={"handle": "amina"})
    assert response.status_code == 200, response.text
    assert response.json()["handle"] == "amina"
    me = client.get("/v1/me")
    assert me.status_code == 200
    assert me.json()["handle"] == "amina"


def test_demo_sign_in_refuses_non_demo_users(client, db: Session) -> None:
    register_user(db, handle="visitor", phone="+254799000111", pin="2580")
    response = client.post("/v1/auth/demo-sign-in", json={"handle": "visitor"})
    assert response.status_code == 404


def test_demo_sign_in_can_be_disabled(client, configure) -> None:
    configure(DEMO_LOGIN_ENABLED="false")
    response = client.post("/v1/auth/demo-sign-in", json={"handle": "amina"})
    assert response.status_code == 404


def test_demo_balances_unchanged(db: Session) -> None:
    assert seed(db) is True
    assert _balances(db) == {
        "amina": 2_036_00,
        "baraka": 2_742_00,
        "wanjiku": 5_899_00,
        "shiku_cooks": 100_00,
        "nairobi_lens": 200_00,
    }


def test_seed_fills_posts_when_wallets_already_exist(db: Session) -> None:
    register_user(db, handle="amina", phone="+254712345000")
    assert db.scalar(select(func.count()).select_from(Post)) == 0
    assert seed(db) is False
    ids = set(db.scalars(select(Post.id)).all())
    assert ids == {
        "post_shiku_pilau",
        "post_lens_uhuru",
        "post_shiku_mandazi",
        "post_lens_karura",
    }
    assert db.scalar(select(func.count()).select_from(Tip)) == 0


def test_seed_message_does_not_attach_to_a_visitor_tip(db: Session) -> None:
    from xmoney.payments.deps import Rails
    from xmoney.payments.jobs import send_due
    from xmoney.payments.models import Topup
    from xmoney.payments.topups import handle_stk_callback, start_topup
    from xmoney.social.seed import SEED_TIP_MESSAGE, seed_social
    from xmoney.tips.models import TipSource
    from xmoney.tips.service import create_tip

    assert seed(db) is True
    visitor = register_user(db, handle="visitor", phone="+254799000111")
    rail = ScriptedRail()
    rail.name = "mock"
    view = start_topup(
        db,
        rail,
        user_id=visitor.id,
        wallet_account_id=visitor.wallet_account_id,
        phone=visitor.phone_e164,
        amount_cents=20_000,
        idempotency_key="fund-visitor",
    )
    send_due(db, rail)
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(db, rail, _callback(topup.checkout_request_id, shillings=200))
    create_tip(
        db,
        Rails.of(rail),
        fan_user_id=visitor.id,
        fan_handle=visitor.handle,
        fan_wallet_id=visitor.wallet_account_id,
        fan_phone=visitor.phone_e164,
        post_id="post_shiku_pilau",
        amount_cents=5_000,
        source=TipSource.WALLET,
        idempotency_key="visitor-tip",
    )
    seed_tip = db.scalar(select(Tip).where(Tip.idempotency_key == "seed:tip:1"))
    assert seed_tip is not None
    db.rollback()
    with db.begin():
        seed_tip = db.scalar(select(Tip).where(Tip.idempotency_key == "seed:tip:1"))
        assert seed_tip is not None
        seed_tip.message = None
    seed_social(db)
    db.expire_all()
    visitor_tip = db.scalar(select(Tip).where(Tip.idempotency_key == "visitor-tip"))
    seed_tip = db.scalar(select(Tip).where(Tip.idempotency_key == "seed:tip:1"))
    assert visitor_tip is not None and visitor_tip.message is None
    assert seed_tip is not None and seed_tip.message == SEED_TIP_MESSAGE


def test_seed_social_is_idempotent(db: Session) -> None:
    assert seed(db) is True
    seed_social(db)
    seed_social(db)
    assert db.scalar(select(func.count()).select_from(Post)) == 4
    assert db.scalar(select(func.count()).select_from(Profile)) == 5
    pilau = db.scalar(select(Tip).where(Tip.post_id == "post_shiku_pilau"))
    assert pilau is not None
    assert pilau.message


def test_reset_clears_social_rows_and_reseeds_four_posts_when_wallets_exist(db: Session) -> None:
    assert seed(db) is True
    visitor = register_user(db, handle="visitor", phone="+254799000111")
    db.rollback()
    with db.begin():
        db.add(
            Post(
                id="post_visitor_one",
                creator_handle="visitor",
                caption="A visitor post",
                posted_at=visitor.created_at,
            )
        )
        db.add(
            Comment(
                id=uuid4(),
                post_id="post_shiku_pilau",
                author_user_id=visitor.id,
                body="Nice pilau",
            )
        )
        amina = lookup_handle(db, "amina")
        db.add(
            Follow(
                id=uuid4(),
                follower_user_id=visitor.id,
                followee_user_id=amina.user_id,
            )
        )
    reset(db)
    db.rollback()
    assert set(db.scalars(select(Post.id)).all()) == {
        "post_shiku_pilau",
        "post_lens_uhuru",
        "post_shiku_mandazi",
        "post_lens_karura",
    }
    assert db.scalar(select(func.count()).select_from(Comment)) == 0
    assert db.scalar(select(func.count()).select_from(Follow)) == 0
    handles = set(db.scalars(select(User.handle)).all())
    assert handles == {demo.handle for demo in DEMO_USERS}
