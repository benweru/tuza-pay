"""Static seeded creator feed. No posts table, no likes/comments/follows backend."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from xmoney.errors import PostNotFound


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

_POSTS_BY_ID: dict[str, FeedPost] = {post.id: post for post in POSTS}


def list_posts() -> tuple[FeedPost, ...]:
    return POSTS


def get_post(post_id: str) -> FeedPost:
    post = _POSTS_BY_ID.get(post_id)
    if post is None:
        raise PostNotFound(f"post {post_id!r} was not found")
    return post
