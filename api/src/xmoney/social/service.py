"""Social reads and writes. Hidden content stays hidden; there is no restore path."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from xmoney.db import release_read_transaction
from xmoney.errors import (
    CommentNotFound,
    Forbidden,
    InvalidCursor,
    InvalidSocial,
    PostNotFound,
    ProfileLocked,
    TipNotFound,
    UserNotFound,
)
from xmoney.identity.models import User
from xmoney.identity.service import lookup_handle
from xmoney.identity.validators import normalize_handle
from xmoney.social.models import Comment, ContentReport, Follow, Post, PostLike, Profile
from xmoney.tips.feed import FeedPost, get_post
from xmoney.tips.models import Tip, TipStatus

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
REPORT_HIDE_THRESHOLD = 3
LOCKED_PROFILE_HANDLE = "amina"
_UNIQUE_VIOLATION = "23505"
_TARGET_TYPES = frozenset({"post", "comment", "tip"})


@dataclass(frozen=True)
class FeedPage:
    posts: list[FeedPost]
    next_cursor: str | None


@dataclass(frozen=True)
class TipMessageView:
    tip_id: UUID
    fan_handle: str
    amount_cents: int
    message: str
    confirmed_at: datetime


@dataclass(frozen=True)
class CommentView:
    id: UUID
    post_id: str
    author_handle: str
    body: str
    created_at: datetime


@dataclass(frozen=True)
class PostDetail:
    post: FeedPost
    comments: list[CommentView]
    tip_messages: list[TipMessageView]
    like_count: int
    liked: bool


@dataclass(frozen=True)
class ProfileView:
    handle: str
    display_name: str
    bio: str | None
    avatar_media_id: UUID | None
    follower_count: int
    following_count: int
    post_count: int


@dataclass(frozen=True)
class ActivityItem:
    kind: str
    actor_handle: str
    target_id: str
    detail: str | None
    created_at: datetime


@dataclass(frozen=True)
class ReportView:
    id: UUID
    target_type: str
    target_id: str
    hidden: bool
    idempotent_replay: bool


def list_feed(
    session: Session,
    *,
    tab: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    viewer_user_id: UUID | None = None,
) -> FeedPage:
    """Public for-you feed, or the signed-in following feed.

    Unpaged when limit and cursor are absent.
    """
    chosen = tab or "for_you"
    if chosen not in {"for_you", "following"}:
        raise InvalidSocial("tab must be for_you or following")
    query = select(Post).where(Post.hidden_at.is_(None))
    if chosen == "following":
        if viewer_user_id is None:
            raise InvalidSocial("following feed requires a session")
        followee_ids = select(Follow.followee_user_id).where(
            Follow.follower_user_id == viewer_user_id
        )
        handles = select(User.handle).where(User.id.in_(followee_ids))
        query = query.where(Post.creator_handle.in_(handles))
    paged = limit is not None or cursor is not None
    if paged:
        capped = DEFAULT_LIMIT if limit is None else max(1, min(limit, MAX_LIMIT))
        query = query.order_by(Post.posted_at.desc(), Post.id.desc()).limit(capped + 1)
        if cursor is not None:
            after = decode_cursor(cursor)
            query = query.where(tuple_(Post.posted_at, Post.id) < tuple_(*after))
        fetched = list(session.scalars(query).all())
        more = len(fetched) > capped
        rows = fetched[:capped]
        posts = [_feed_post(row) for row in rows]
        next_cursor = encode_cursor(rows[-1].posted_at, rows[-1].id) if more and rows else None
        return FeedPage(posts=posts, next_cursor=next_cursor)
    visible = session.scalars(query.order_by(Post.posted_at.asc(), Post.id.asc())).all()
    return FeedPage(posts=[_feed_post(row) for row in visible], next_cursor=None)


def read_post(session: Session, post_id: str, *, viewer_user_id: UUID | None = None) -> PostDetail:
    post = get_post(session, post_id)
    comments = list_comments(session, post_id)
    tip_messages = list_tip_messages(session, post_id)
    like_count = int(
        session.scalar(
            select(func.count()).select_from(PostLike).where(PostLike.post_id == post_id)
        )
        or 0
    )
    liked = False
    if viewer_user_id is not None:
        liked = (
            session.scalar(
                select(PostLike.id).where(
                    PostLike.post_id == post_id, PostLike.user_id == viewer_user_id
                )
            )
            is not None
        )
    return PostDetail(
        post=post,
        comments=comments,
        tip_messages=tip_messages,
        like_count=like_count,
        liked=liked,
    )


def list_comments(session: Session, post_id: str) -> list[CommentView]:
    get_post(session, post_id)
    rows = session.execute(
        select(Comment, User.handle)
        .join(User, User.id == Comment.author_user_id)
        .where(Comment.post_id == post_id, Comment.hidden_at.is_(None))
        .order_by(Comment.created_at.asc(), Comment.id.asc())
    ).all()
    return [
        CommentView(
            id=comment.id,
            post_id=comment.post_id,
            author_handle=handle,
            body=comment.body,
            created_at=comment.created_at,
        )
        for comment, handle in rows
    ]


def list_tip_messages(session: Session, post_id: str) -> list[TipMessageView]:
    rows = session.execute(
        select(Tip, User.handle)
        .join(User, User.id == Tip.fan_user_id)
        .where(
            Tip.post_id == post_id,
            Tip.status == TipStatus.CONFIRMED.value,
            Tip.message.is_not(None),
            Tip.hidden_at.is_(None),
        )
        .order_by(Tip.confirmed_at.desc(), Tip.id.desc())
    ).all()
    messages: list[TipMessageView] = []
    for tip, handle in rows:
        if tip.message and tip.confirmed_at is not None:
            messages.append(
                TipMessageView(
                    tip_id=tip.id,
                    fan_handle=handle,
                    amount_cents=tip.amount_cents,
                    message=tip.message,
                    confirmed_at=tip.confirmed_at,
                )
            )
    return messages


def create_post(
    session: Session,
    *,
    creator_handle: str,
    caption: str,
    now: datetime | None = None,
) -> FeedPost:
    text = caption.strip()
    if not text or len(text) > 500:
        raise InvalidSocial("caption must be 1 to 500 characters")
    ts = now or datetime.now(UTC)
    post_id = f"post_{uuid4().hex[:32]}"
    release_read_transaction(session)
    with session.begin():
        session.add(
            Post(
                id=post_id,
                creator_handle=creator_handle,
                caption=text,
                posted_at=ts,
            )
        )
    return FeedPost(id=post_id, creator_handle=creator_handle, caption=text, posted_at=ts)


def delete_own_post(
    session: Session, *, post_id: str, actor_handle: str, now: datetime | None = None
) -> None:
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        post = session.get(Post, post_id)
        if post is None or post.hidden_at is not None:
            raise PostNotFound(f"post {post_id!r} was not found")
        if post.creator_handle != actor_handle:
            raise Forbidden("only the author can delete this post")
        post.hidden_at = ts


def create_comment(
    session: Session,
    *,
    post_id: str,
    author_user_id: UUID,
    author_handle: str,
    body: str,
    now: datetime | None = None,
) -> CommentView:
    get_post(session, post_id)
    text = body.strip()
    if not text or len(text) > 500:
        raise InvalidSocial("comment must be 1 to 500 characters")
    ts = now or datetime.now(UTC)
    comment_id = uuid4()
    release_read_transaction(session)
    with session.begin():
        session.add(
            Comment(
                id=comment_id,
                post_id=post_id,
                author_user_id=author_user_id,
                body=text,
                created_at=ts,
            )
        )
    return CommentView(
        id=comment_id,
        post_id=post_id,
        author_handle=author_handle,
        body=text,
        created_at=ts,
    )


def delete_own_comment(
    session: Session, *, comment_id: UUID, actor_user_id: UUID, now: datetime | None = None
) -> None:
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        comment = session.get(Comment, comment_id)
        if comment is None or comment.hidden_at is not None:
            raise CommentNotFound("no such comment")
        if comment.author_user_id != actor_user_id:
            raise Forbidden("only the author can delete this comment")
        comment.hidden_at = ts


def hide_comment_as_creator(
    session: Session,
    *,
    comment_id: UUID,
    creator_handle: str,
    now: datetime | None = None,
) -> None:
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        comment = session.get(Comment, comment_id)
        if comment is None:
            raise CommentNotFound("no such comment")
        post = session.get(Post, comment.post_id)
        if post is None or post.creator_handle != creator_handle:
            raise Forbidden("only the post creator can hide this comment")
        if comment.hidden_at is None:
            comment.hidden_at = ts


def hide_tip_message_as_creator(
    session: Session,
    *,
    tip_id: UUID,
    creator_user_id: UUID,
    now: datetime | None = None,
) -> None:
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        tip = session.get(Tip, tip_id)
        if tip is None:
            raise TipNotFound("no such tip")
        if tip.creator_user_id != creator_user_id:
            raise Forbidden("only the post creator can hide this tip message")
        if tip.hidden_at is None:
            tip.hidden_at = ts


def like_post(session: Session, *, post_id: str, user_id: UUID) -> None:
    get_post(session, post_id)
    release_read_transaction(session)
    try:
        with session.begin():
            session.add(PostLike(id=uuid4(), user_id=user_id, post_id=post_id))
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
            raise
        session.rollback()


def unlike_post(session: Session, *, post_id: str, user_id: UUID) -> None:
    release_read_transaction(session)
    with session.begin():
        row = session.scalar(
            select(PostLike).where(PostLike.post_id == post_id, PostLike.user_id == user_id)
        )
        if row is not None:
            session.delete(row)


def follow_handle(session: Session, *, follower_user_id: UUID, handle: str) -> None:
    followee = lookup_handle(session, handle)
    if followee.user_id == follower_user_id:
        raise InvalidSocial("you cannot follow yourself")
    release_read_transaction(session)
    try:
        with session.begin():
            session.add(
                Follow(
                    id=uuid4(),
                    follower_user_id=follower_user_id,
                    followee_user_id=followee.user_id,
                )
            )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
            raise
        session.rollback()


def unfollow_handle(session: Session, *, follower_user_id: UUID, handle: str) -> None:
    followee = lookup_handle(session, handle)
    release_read_transaction(session)
    with session.begin():
        row = session.scalar(
            select(Follow).where(
                Follow.follower_user_id == follower_user_id,
                Follow.followee_user_id == followee.user_id,
            )
        )
        if row is not None:
            session.delete(row)


def read_profile(session: Session, handle: str) -> ProfileView:
    normalized = normalize_handle(handle)
    user = session.scalar(select(User).where(User.handle == normalized))
    if user is None:
        raise UserNotFound(f"@{normalized} is not registered")
    profile = session.get(Profile, user.id)
    display_name = profile.display_name if profile and profile.display_name else user.handle
    bio = profile.bio if profile is not None else None
    avatar = profile.avatar_media_id if profile is not None else None
    follower_count = int(
        session.scalar(
            select(func.count()).select_from(Follow).where(Follow.followee_user_id == user.id)
        )
        or 0
    )
    following_count = int(
        session.scalar(
            select(func.count()).select_from(Follow).where(Follow.follower_user_id == user.id)
        )
        or 0
    )
    post_count = int(
        session.scalar(
            select(func.count())
            .select_from(Post)
            .where(Post.creator_handle == user.handle, Post.hidden_at.is_(None))
        )
        or 0
    )
    return ProfileView(
        handle=user.handle,
        display_name=display_name,
        bio=bio,
        avatar_media_id=avatar,
        follower_count=follower_count,
        following_count=following_count,
        post_count=post_count,
    )


def update_own_profile(
    session: Session,
    *,
    user_id: UUID,
    handle: str,
    display_name: str | None,
    bio: str | None,
    now: datetime | None = None,
) -> ProfileView:
    if handle == LOCKED_PROFILE_HANDLE:
        raise ProfileLocked("the shared @amina demo profile cannot be edited")
    name = display_name.strip() if display_name is not None else None
    about = bio.strip() if bio is not None else None
    if name is not None and (not name or len(name) > 80):
        raise InvalidSocial("display_name must be 1 to 80 characters")
    if about is not None and len(about) > 280:
        raise InvalidSocial("bio must be at most 280 characters")
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        profile = session.get(Profile, user_id)
        if profile is None:
            profile = Profile(user_id=user_id, display_name=name, bio=about, updated_at=ts)
            session.add(profile)
        else:
            if display_name is not None:
                profile.display_name = name
            if bio is not None:
                profile.bio = about or None
            profile.updated_at = ts
    return read_profile(session, handle)


def list_activity(session: Session, *, user_id: UUID, limit: int = 50) -> list[ActivityItem]:
    capped = max(1, min(limit, MAX_LIMIT))
    items: list[ActivityItem] = []
    likes = session.execute(
        select(PostLike, User.handle)
        .join(User, User.id == PostLike.user_id)
        .where(PostLike.user_id == user_id)
    ).all()
    for like, handle in likes:
        items.append(
            ActivityItem(
                kind="like",
                actor_handle=handle,
                target_id=like.post_id,
                detail=None,
                created_at=like.created_at,
            )
        )
    comments = session.execute(
        select(Comment, User.handle)
        .join(User, User.id == Comment.author_user_id)
        .where(Comment.author_user_id == user_id, Comment.hidden_at.is_(None))
    ).all()
    for comment, handle in comments:
        items.append(
            ActivityItem(
                kind="comment",
                actor_handle=handle,
                target_id=str(comment.id),
                detail=comment.body,
                created_at=comment.created_at,
            )
        )
    follows = session.execute(
        select(Follow, User.handle)
        .join(User, User.id == Follow.followee_user_id)
        .where(Follow.follower_user_id == user_id)
    ).all()
    actor = session.get(User, user_id)
    actor_handle = actor.handle if actor is not None else ""
    for follow, handle in follows:
        items.append(
            ActivityItem(
                kind="follow",
                actor_handle=actor_handle,
                target_id=handle,
                detail=None,
                created_at=follow.created_at,
            )
        )
    tips = session.scalars(
        select(Tip).where(
            (Tip.fan_user_id == user_id) | (Tip.creator_user_id == user_id),
            Tip.status == TipStatus.CONFIRMED.value,
        )
    ).all()
    for tip in tips:
        fan = session.get(User, tip.fan_user_id)
        items.append(
            ActivityItem(
                kind="tip",
                actor_handle=fan.handle if fan is not None else "",
                target_id=str(tip.id),
                detail=tip.message,
                created_at=tip.confirmed_at or tip.created_at,
            )
        )
    items.sort(key=lambda item: (item.created_at, item.target_id), reverse=True)
    return items[:capped]


def report_content(
    session: Session,
    *,
    reporter_user_id: UUID,
    target_type: str,
    target_id: str,
    reason: str | None = None,
    now: datetime | None = None,
) -> ReportView:
    if target_type not in _TARGET_TYPES:
        raise InvalidSocial("target_type must be post, comment, or tip")
    target_id = _canonical_target_id(target_type, target_id)
    ts = now or datetime.now(UTC)
    report_id = uuid4()
    replay = False
    release_read_transaction(session)
    try:
        with session.begin():
            # Lock even when hidden, so a retry of the report that hid the target can replay.
            hidden_already = _lock_target(session, target_type, target_id)
            existing = _existing_report(session, reporter_user_id, target_type, target_id)
            if existing is not None:
                return ReportView(
                    id=existing.id,
                    target_type=target_type,
                    target_id=target_id,
                    hidden=hidden_already or _is_hidden(session, target_type, target_id),
                    idempotent_replay=True,
                )
            if hidden_already:
                _raise_missing_target(target_type, target_id)
            session.add(
                ContentReport(
                    id=report_id,
                    reporter_user_id=reporter_user_id,
                    target_type=target_type,
                    target_id=target_id,
                    reason=reason,
                    created_at=ts,
                )
            )
            session.flush()
            hidden = _hide_if_reported(session, target_type, target_id, ts)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
            raise
        session.rollback()
        existing = _existing_report(session, reporter_user_id, target_type, target_id)
        if existing is None:
            raise
        report_id = existing.id
        replay = True
        hidden = _is_hidden(session, target_type, target_id)
    return ReportView(
        id=report_id,
        target_type=target_type,
        target_id=target_id,
        hidden=hidden,
        idempotent_replay=replay,
    )


def hide_content(
    session: Session,
    *,
    target_type: str,
    target_id: str,
    now: datetime | None = None,
) -> None:
    if target_type not in _TARGET_TYPES:
        raise InvalidSocial("target_type must be post, comment, or tip")
    target_id = _canonical_target_id(target_type, target_id)
    ts = now or datetime.now(UTC)
    release_read_transaction(session)
    with session.begin():
        _set_hidden(session, target_type, target_id, ts)


def encode_cursor(posted_at: datetime, post_id: str) -> str:
    raw = f"{posted_at.isoformat()}|{post_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        stamp, post_id = raw.split("|", 1)
        posted_at = datetime.fromisoformat(stamp)
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise InvalidCursor("cursor is not one this API issued") from exc
    if posted_at.tzinfo is None or not post_id:
        raise InvalidCursor("cursor is not one this API issued")
    return posted_at, post_id


def _feed_post(post: Post) -> FeedPost:
    return FeedPost(
        id=post.id,
        creator_handle=post.creator_handle,
        caption=post.caption,
        posted_at=post.posted_at,
    )


def _existing_report(
    session: Session, reporter_user_id: UUID, target_type: str, target_id: str
) -> ContentReport | None:
    return session.scalar(
        select(ContentReport).where(
            ContentReport.reporter_user_id == reporter_user_id,
            ContentReport.target_type == target_type,
            ContentReport.target_id == target_id,
        )
    )


def _canonical_target_id(target_type: str, target_id: str) -> str:
    """Store comment and tip ids in one UUID spelling so reports cannot be split."""
    if target_type == "post":
        return target_id
    try:
        return str(UUID(target_id))
    except ValueError as exc:
        if target_type == "comment":
            raise CommentNotFound("no such comment") from exc
        raise TipNotFound("no such tip") from exc


def _raise_missing_target(target_type: str, target_id: str) -> None:
    if target_type == "post":
        raise PostNotFound(f"post {target_id!r} was not found")
    if target_type == "comment":
        raise CommentNotFound("no such comment")
    raise TipNotFound("no such tip")


def _lock_target(session: Session, target_type: str, target_id: str) -> bool:
    """Lock the target row. Returns True when it is already hidden. Missing rows still 404."""
    if target_type == "post":
        locked = session.scalar(select(Post).where(Post.id == target_id).with_for_update())
        if locked is None:
            raise PostNotFound(f"post {target_id!r} was not found")
        return locked.hidden_at is not None
    if target_type == "comment":
        try:
            comment_id = UUID(target_id)
        except ValueError as exc:
            raise CommentNotFound("no such comment") from exc
        locked_comment = session.scalar(
            select(Comment).where(Comment.id == comment_id).with_for_update()
        )
        if locked_comment is None:
            raise CommentNotFound("no such comment")
        post = session.get(Post, locked_comment.post_id)
        post_hidden = post is None or post.hidden_at is not None
        return locked_comment.hidden_at is not None or post_hidden
    try:
        tip_id = UUID(target_id)
    except ValueError as exc:
        raise TipNotFound("no such tip") from exc
    locked_tip = session.scalar(select(Tip).where(Tip.id == tip_id).with_for_update())
    if (
        locked_tip is None
        or locked_tip.status != TipStatus.CONFIRMED.value
        or not locked_tip.message
    ):
        raise TipNotFound("no such tip")
    return locked_tip.hidden_at is not None


def _hide_if_reported(session: Session, target_type: str, target_id: str, ts: datetime) -> bool:
    count = int(
        session.scalar(
            select(func.count())
            .select_from(ContentReport)
            .where(
                ContentReport.target_type == target_type,
                ContentReport.target_id == target_id,
            )
        )
        or 0
    )
    if count >= REPORT_HIDE_THRESHOLD:
        _set_hidden(session, target_type, target_id, ts)
        return True
    return _is_hidden(session, target_type, target_id)


def _set_hidden(session: Session, target_type: str, target_id: str, ts: datetime) -> None:
    if target_type == "post":
        found_post = session.get(Post, target_id)
        if found_post is None:
            raise PostNotFound(f"post {target_id!r} was not found")
        if found_post.hidden_at is None:
            found_post.hidden_at = ts
        return
    if target_type == "comment":
        try:
            comment_id = UUID(target_id)
        except ValueError as exc:
            raise CommentNotFound("no such comment") from exc
        found_comment = session.get(Comment, comment_id)
        if found_comment is None:
            raise CommentNotFound("no such comment")
        if found_comment.hidden_at is None:
            found_comment.hidden_at = ts
        return
    try:
        tip_id = UUID(target_id)
    except ValueError as exc:
        raise TipNotFound("no such tip") from exc
    found_tip = session.get(Tip, tip_id)
    if found_tip is None:
        raise TipNotFound("no such tip")
    if found_tip.hidden_at is None:
        found_tip.hidden_at = ts


def _is_hidden(session: Session, target_type: str, target_id: str) -> bool:
    if target_type == "post":
        post = session.get(Post, target_id)
        return post is None or post.hidden_at is not None
    if target_type == "comment":
        try:
            comment = session.get(Comment, UUID(target_id))
        except ValueError:
            return True
        return comment is None or comment.hidden_at is not None
    try:
        tip = session.get(Tip, UUID(target_id))
    except ValueError:
        return True
    return tip is None or tip.hidden_at is not None
