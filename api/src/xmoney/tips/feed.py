"""Creator feed posts stored in Postgres. Seed ids stay the four original post ids."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from xmoney.errors import PostNotFound
from xmoney.social.models import Post


@dataclass(frozen=True)
class FeedPost:
    id: str
    creator_handle: str
    caption: str
    posted_at: datetime


POSTS: tuple[FeedPost, ...] = (
    FeedPost(
        id="post_shiku_pilau",
        creator_handle="shiku_cooks",
        caption="Swahili beef pilau with kachumbari — full spice ratio from Ngara market.",
        posted_at=datetime(2026, 12, 10, 9, 30, tzinfo=UTC),
    ),
    FeedPost(
        id="post_lens_uhuru",
        creator_handle="nairobi_lens",
        caption="Golden hour over Uhuru Park after the afternoon rain. Shot on 50mm.",
        posted_at=datetime(2026, 12, 11, 15, 45, tzinfo=UTC),
    ),
    FeedPost(
        id="post_shiku_mandazi",
        creator_handle="shiku_cooks",
        caption="Cardamom coconut mahamri that stay soft till evening chai.",
        posted_at=datetime(2026, 12, 12, 6, 15, tzinfo=UTC),
    ),
    FeedPost(
        id="post_lens_karura",
        creator_handle="nairobi_lens",
        caption="Morning mist on the Karura Forest waterfall trail before the runners arrive.",
        posted_at=datetime(2026, 12, 13, 5, 50, tzinfo=UTC),
    ),
)


def list_posts(session: Session) -> tuple[FeedPost, ...]:
    rows = session.scalars(
        select(Post).where(Post.hidden_at.is_(None)).order_by(Post.posted_at.asc(), Post.id.asc())
    ).all()
    return tuple(_feed_post(row) for row in rows)


def get_post(session: Session, post_id: str) -> FeedPost:
    post = session.get(Post, post_id)
    if post is None or post.hidden_at is not None:
        raise PostNotFound(f"post {post_id!r} was not found")
    return _feed_post(post)


def _feed_post(post: Post) -> FeedPost:
    return FeedPost(
        id=post.id,
        creator_handle=post.creator_handle,
        caption=post.caption,
        posted_at=post.posted_at,
    )
