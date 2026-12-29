"""Social backend: tip messages, moderation, profiles, activity, and rate limits."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from tests.topup_helpers import ScriptedRail
else:
    from topup_helpers import ScriptedRail

from xmoney.console.models import StaffAuditEvent
from xmoney.console.service import seed_staff_user
from xmoney.demo import seed
from xmoney.identity.models import User
from xmoney.identity.service import lookup_handle
from xmoney.payments.deps import Rails
from xmoney.payments.jobs import send_due
from xmoney.payments.models import Topup
from xmoney.payments.topups import handle_stk_callback, start_topup
from xmoney.ratelimit.service import SOCIAL_WRITE
from xmoney.social.models import Post
from xmoney.tips.models import Tip, TipStatus

PIN = "2580"


def _callback(checkout: str, *, shillings: int) -> dict[str, Any]:
    return {
        "Body": {
            "stkCallback": {
                "MerchantRequestID": "m-1",
                "CheckoutRequestID": checkout,
                "ResultCode": 0,
                "ResultDesc": "ok",
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": shillings},
                        {"Name": "MpesaReceiptNumber", "Value": "SBOXSOC0001"},
                        {"Name": "PhoneNumber", "Value": 254712345000},
                    ]
                },
            }
        }
    }


def _fund(db: Session, handle: str, amount_cents: int) -> None:
    rail = ScriptedRail()
    rail.name = "mock"
    user = lookup_handle(db, handle)
    phone = db.scalar(select(User.phone_e164).where(User.id == user.user_id))
    assert phone is not None
    view = start_topup(
        db,
        rail,
        user_id=user.user_id,
        wallet_account_id=user.wallet_account_id,
        phone=phone,
        amount_cents=amount_cents,
        idempotency_key=f"fund-{handle}",
    )
    send_due(db, rail)
    topup = db.get(Topup, view.id, populate_existing=True)
    assert topup is not None and topup.checkout_request_id is not None
    handle_stk_callback(
        db, rail, _callback(topup.checkout_request_id, shillings=amount_cents // 100)
    )


def _staff(client: TestClient, db: Session) -> None:
    seed_staff_user(db, handle="ops", pin=PIN)
    response = client.post("/v1/console/sign-in", json={"handle": "ops", "pin": PIN})
    assert response.status_code == 200, response.text


def test_tip_message_shows_only_after_confirmation(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    db: Session,
    insert_seed_posts: None,
) -> None:
    from xmoney.main import app
    from xmoney.payments.deps import get_rails

    rail = ScriptedRail()
    rail.name = "mock"
    app.dependency_overrides[get_rails] = lambda: Rails.of(rail)
    try:
        sign_up("shiku_cooks", "+254711444000")
        sign_up("amina", "+254712345000")
        _fund(db, "amina", 80_000)

        silent = client.post(
            "/v1/tips",
            json={"post_id": "post_shiku_pilau", "amount_cents": 10_000, "source": "wallet"},
            headers={"Idempotency-Key": "no-message"},
        )
        assert silent.status_code == 201, silent.text

        pending = client.post(
            "/v1/tips",
            json={
                "post_id": "post_shiku_pilau",
                "amount_cents": 10_000,
                "source": "mpesa",
                "message": "Pending thanks",
            },
            headers={"Idempotency-Key": "pending-message"},
        )
        assert pending.status_code == 201, pending.text
        public = client.get("/v1/posts/post_shiku_pilau")
        assert public.status_code == 200, public.text
        assert public.json()["tip_messages"] == []

        failed = db.get(Tip, UUID(pending.json()["id"]))
        assert failed is not None
        db.rollback()
        with db.begin():
            row = db.get(Tip, failed.id)
            assert row is not None
            row.status = TipStatus.FAILED.value
            row.failure_reason = "cancelled"
        still_private = client.get("/v1/posts/post_shiku_pilau")
        assert still_private.json()["tip_messages"] == []

        confirmed = client.post(
            "/v1/tips",
            json={
                "post_id": "post_shiku_pilau",
                "amount_cents": 10_000,
                "source": "wallet",
                "message": "Asante for the pilau",
            },
            headers={"Idempotency-Key": "confirmed-message"},
        )
        assert confirmed.status_code == 201, confirmed.text
        shown = client.get("/v1/posts/post_shiku_pilau")
        messages = shown.json()["tip_messages"]
        assert len(messages) == 1
        assert messages[0]["fan_handle"] == "amina"
        assert messages[0]["amount_cents"] == 10_000
        assert messages[0]["message"] == "Asante for the pilau"
    finally:
        app.dependency_overrides.pop(get_rails, None)


def test_hidden_content_stays_hidden(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    db: Session,
    insert_seed_posts: None,
) -> None:
    sign_up("shiku_cooks", "+254711444000")
    author = client.post("/v1/posts", json={"caption": "Author post"})
    assert author.status_code == 201, author.text
    author_post = author.json()["id"]

    reporters: list[TestClient] = []
    for i, phone in enumerate(("+254711000001", "+254711000002", "+254711000003"), start=1):
        other = TestClient(client.app)
        sign_up(f"fan{i}", phone, http=other)
        reporters.append(other)
        reported = other.post(
            "/v1/reports", json={"target_type": "post", "target_id": "post_shiku_pilau"}
        )
        assert reported.status_code == 201, reported.text
    ids = {post["id"] for post in client.get("/v1/feed").json()["posts"]}
    assert "post_shiku_pilau" not in ids
    assert client.get("/v1/posts/post_shiku_pilau").status_code == 404

    deleted = client.delete(f"/v1/posts/{author_post}")
    assert deleted.status_code == 204
    assert client.get(f"/v1/posts/{author_post}").status_code == 404

    sign_up("nairobi_lens", "+254722555000")
    commenter = TestClient(client.app)
    sign_up("commenter", "+254711000004", http=commenter)
    comment = commenter.post("/v1/posts/post_lens_uhuru/comments", json={"body": "Lovely light"})
    assert comment.status_code == 201, comment.text
    comment_id = comment.json()["id"]
    hidden_comment = client.post(f"/v1/comments/{comment_id}/hide")
    assert hidden_comment.status_code == 204, hidden_comment.text
    comments = client.get("/v1/posts/post_lens_uhuru/comments")
    assert comments.json()["comments"] == []

    _staff(client, db)
    staff_hide = client.post(
        "/v1/console/content/hide",
        json={"target_type": "post", "target_id": "post_lens_karura"},
    )
    assert staff_hide.status_code == 204, staff_hide.text
    assert client.get("/v1/posts/post_lens_karura").status_code == 404
    db.rollback()
    hidden_row = db.get(Post, "post_lens_karura")
    assert hidden_row is not None and hidden_row.hidden_at is not None
    for other in reporters:
        other.close()
    commenter.close()


def test_report_retry_after_hide_replays(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    insert_seed_posts: None,
) -> None:
    sign_up("shiku_cooks", "+254711444000")
    reporters: list[TestClient] = []
    try:
        for i, phone in enumerate(("+254711000011", "+254711000012", "+254711000013"), start=1):
            other = TestClient(client.app)
            sign_up(f"hidefan{i}", phone, http=other)
            reporters.append(other)
            reported = other.post(
                "/v1/reports", json={"target_type": "post", "target_id": "post_shiku_pilau"}
            )
            assert reported.status_code == 201, reported.text
        assert client.get("/v1/posts/post_shiku_pilau").status_code == 404
        again = reporters[0].post(
            "/v1/reports", json={"target_type": "post", "target_id": "post_shiku_pilau"}
        )
        assert again.status_code == 201, again.text
        assert again.json()["idempotent_replay"] is True
        assert again.json()["hidden"] is True
    finally:
        for other in reporters:
            other.close()


def _confirmed_tip_message(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    db: Session,
) -> str:
    from xmoney.main import app
    from xmoney.payments.deps import get_rails

    rail = ScriptedRail()
    rail.name = "mock"
    app.dependency_overrides[get_rails] = lambda: Rails.of(rail)
    try:
        sign_up("shiku_cooks", "+254711444000")
        sign_up("amina", "+254712345000")
        _fund(db, "amina", 40_000)
        tipped = client.post(
            "/v1/tips",
            json={
                "post_id": "post_shiku_pilau",
                "amount_cents": 10_000,
                "source": "wallet",
                "message": "Public thanks",
            },
            headers={"Idempotency-Key": "report-tip"},
        )
        assert tipped.status_code == 201, tipped.text
        return str(tipped.json()["id"])
    finally:
        app.dependency_overrides.pop(get_rails, None)


def test_comment_and_tip_reports_hide_and_replay(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    db: Session,
    insert_seed_posts: None,
) -> None:
    tip_id = _confirmed_tip_message(client, sign_up, db)
    commenter = TestClient(client.app)
    sign_up("commenter", "+254711000021", http=commenter)
    comment = commenter.post("/v1/posts/post_shiku_pilau/comments", json={"body": "Looks good"})
    assert comment.status_code == 201, comment.text
    comment_id = comment.json()["id"]
    reporters: list[TestClient] = []
    try:
        for i, phone in enumerate(("+254711000022", "+254711000023", "+254711000024"), start=1):
            other = TestClient(client.app)
            sign_up(f"modfan{i}", phone, http=other)
            reporters.append(other)
        first = reporters[0].post(
            "/v1/reports", json={"target_type": "comment", "target_id": comment_id.upper()}
        )
        assert first.status_code == 201, first.text
        same_account = reporters[0].post(
            "/v1/reports",
            json={"target_type": "comment", "target_id": comment_id.replace("-", "")},
        )
        assert same_account.status_code == 201, same_account.text
        assert same_account.json()["idempotent_replay"] is True
        spellings = (comment_id.upper(), comment_id.replace("-", ""), comment_id)
        for other, spelling in zip(reporters, spellings, strict=True):
            reported = other.post(
                "/v1/reports", json={"target_type": "comment", "target_id": spelling}
            )
            assert reported.status_code == 201, reported.text
        comments = client.get("/v1/posts/post_shiku_pilau/comments")
        assert comments.json()["comments"] == []
        again = reporters[0].post(
            "/v1/reports", json={"target_type": "comment", "target_id": comment_id}
        )
        assert again.status_code == 201, again.text
        assert again.json()["idempotent_replay"] is True

        tip_spellings = (tip_id.upper(), tip_id.replace("-", ""), tip_id)
        for other, spelling in zip(reporters, tip_spellings, strict=True):
            reported = other.post("/v1/reports", json={"target_type": "tip", "target_id": spelling})
            assert reported.status_code == 201, reported.text
        shown = client.get("/v1/posts/post_shiku_pilau")
        assert shown.json()["tip_messages"] == []
        tip_again = reporters[0].post(
            "/v1/reports", json={"target_type": "tip", "target_id": tip_id}
        )
        assert tip_again.status_code == 201, tip_again.text
        assert tip_again.json()["idempotent_replay"] is True
    finally:
        commenter.close()
        for other in reporters:
            other.close()


def test_duplicate_report_from_same_account_does_not_hide(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    insert_seed_posts: None,
) -> None:
    sign_up("shiku_cooks", "+254711444000")
    sign_up("amina", "+254712345000")
    first = client.post(
        "/v1/reports", json={"target_type": "post", "target_id": "post_shiku_pilau"}
    )
    assert first.status_code == 201, first.text
    again = client.post(
        "/v1/reports", json={"target_type": "post", "target_id": "post_shiku_pilau"}
    )
    assert again.status_code == 201, again.text
    assert again.json()["idempotent_replay"] is True
    with TestClient(client.app) as other:
        sign_up("baraka", "+254733111000", http=other)
        second = other.post(
            "/v1/reports", json={"target_type": "post", "target_id": "post_shiku_pilau"}
        )
        assert second.status_code == 201, second.text
    ids = {post["id"] for post in client.get("/v1/feed").json()["posts"]}
    assert "post_shiku_pilau" in ids
    assert client.get("/v1/posts/post_shiku_pilau").status_code == 200


def test_like_unlike_follow_unfollow_comment_activity_and_profile_read(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    insert_seed_posts: None,
) -> None:
    sign_up("shiku_cooks", "+254711444000")
    sign_up("amina", "+254712345000")
    liked = client.post("/v1/posts/post_shiku_pilau/likes")
    assert liked.status_code == 204
    post = client.get("/v1/posts/post_shiku_pilau")
    assert post.json()["liked"] is True
    assert post.json()["like_count"] == 1
    unliked = client.delete("/v1/posts/post_shiku_pilau/likes")
    assert unliked.status_code == 204
    assert client.get("/v1/posts/post_shiku_pilau").json()["liked"] is False

    followed = client.post("/v1/follows/shiku_cooks")
    assert followed.status_code == 204
    profile = client.get("/v1/profiles/shiku_cooks")
    assert profile.status_code == 200, profile.text
    assert profile.json()["handle"] == "shiku_cooks"
    assert profile.json()["follower_count"] == 1
    following = client.get("/v1/feed", params={"tab": "following"})
    assert following.status_code == 200
    assert {item["creator_handle"] for item in following.json()["posts"]} == {"shiku_cooks"}
    unfollowed = client.delete("/v1/follows/shiku_cooks")
    assert unfollowed.status_code == 204
    assert client.get("/v1/profiles/shiku_cooks").json()["follower_count"] == 0

    comment = client.post(
        "/v1/posts/post_shiku_pilau/comments", json={"body": "Saving this recipe"}
    )
    assert comment.status_code == 201, comment.text
    listed = client.get("/v1/posts/post_shiku_pilau/comments")
    assert listed.json()["comments"][0]["body"] == "Saving this recipe"

    client.post("/v1/posts/post_shiku_pilau/likes")
    client.post("/v1/follows/shiku_cooks")
    activity = client.get("/v1/activity")
    assert activity.status_code == 200, activity.text
    kinds = {item["kind"] for item in activity.json()["items"]}
    assert {"like", "comment", "follow"} <= kinds


def test_amina_profile_cannot_be_edited(client: TestClient, db: Session) -> None:
    seed(db)
    signed = client.post("/v1/auth/demo-sign-in", json={"handle": "amina"})
    assert signed.status_code == 200, signed.text
    response = client.put("/v1/profiles/me", json={"display_name": "Amina", "bio": "Hi"})
    assert response.status_code == 403
    assert response.json()["error"] == "profile_locked"


def test_staff_cannot_restore_hidden_content(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    db: Session,
    insert_seed_posts: None,
) -> None:
    sign_up("shiku_cooks", "+254711444000")
    _staff(client, db)
    hidden = client.post(
        "/v1/console/content/hide",
        json={"target_type": "post", "target_id": "post_shiku_mandazi"},
    )
    assert hidden.status_code == 204, hidden.text
    restore = client.post(
        "/v1/console/content/restore",
        json={"target_type": "post", "target_id": "post_shiku_mandazi"},
    )
    assert restore.status_code == 404
    assert client.get("/v1/posts/post_shiku_mandazi").status_code == 404
    db.rollback()
    events = db.scalars(
        select(StaffAuditEvent).where(StaffAuditEvent.action == "hide_content")
    ).all()
    assert len(events) == 1


def test_social_write_rate_limit(
    client: TestClient,
    sign_up: Callable[..., dict[str, Any]],
    configure: Callable[..., None],
    insert_seed_posts: None,
) -> None:
    configure(RATE_LIMITS_ENABLED="true")
    sign_up("amina", "+254712345000")
    for _ in range(SOCIAL_WRITE.limit):
        liked = client.post("/v1/posts/post_shiku_pilau/likes")
        assert liked.status_code == 204, liked.text
    refused = client.post("/v1/posts/post_shiku_pilau/likes")
    assert refused.status_code == 429
    assert refused.json()["error"] == "rate_limited"


def test_create_post_rejects_image_bytes(
    client: TestClient, sign_up: Callable[..., dict[str, Any]]
) -> None:
    sign_up("amina", "+254712345000")
    response = client.post(
        "/v1/posts",
        json={"caption": "No photo yet", "image": "aaaa", "media": "bbbb"},
    )
    assert response.status_code == 422
