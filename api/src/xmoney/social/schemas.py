"""HTTP shapes for social posts, profiles, activity, and reports."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from xmoney.social.service import (
    ActivityItem,
    CommentView,
    PostDetail,
    ProfileView,
    ReportView,
    TipMessageView,
)
from xmoney.tips.feed import FeedPost


class FeedPostOut(BaseModel):
    id: str
    creator_handle: str
    caption: str
    posted_at: datetime

    @classmethod
    def of(cls, post: FeedPost) -> FeedPostOut:
        return cls(
            id=post.id,
            creator_handle=post.creator_handle,
            caption=post.caption,
            posted_at=post.posted_at,
        )


class CommentOut(BaseModel):
    id: UUID
    post_id: str
    author_handle: str
    body: str
    created_at: datetime

    @classmethod
    def of(cls, view: CommentView) -> CommentOut:
        return cls(
            id=view.id,
            post_id=view.post_id,
            author_handle=view.author_handle,
            body=view.body,
            created_at=view.created_at,
        )


class TipMessageOut(BaseModel):
    tip_id: UUID
    fan_handle: str
    amount_cents: int
    message: str
    confirmed_at: datetime

    @classmethod
    def of(cls, view: TipMessageView) -> TipMessageOut:
        return cls(
            tip_id=view.tip_id,
            fan_handle=view.fan_handle,
            amount_cents=view.amount_cents,
            message=view.message,
            confirmed_at=view.confirmed_at,
        )


class PostDetailOut(BaseModel):
    id: str
    creator_handle: str
    caption: str
    posted_at: datetime
    comments: list[CommentOut]
    tip_messages: list[TipMessageOut]
    like_count: int
    liked: bool

    @classmethod
    def of(cls, view: PostDetail) -> PostDetailOut:
        return cls(
            id=view.post.id,
            creator_handle=view.post.creator_handle,
            caption=view.post.caption,
            posted_at=view.post.posted_at,
            comments=[CommentOut.of(item) for item in view.comments],
            tip_messages=[TipMessageOut.of(item) for item in view.tip_messages],
            like_count=view.like_count,
            liked=view.liked,
        )


class PostIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caption: str = Field(min_length=1, max_length=500, examples=["Ugali with sukuma wiki."])


class CommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=500, examples=["This looks delicious."])


class ProfileOut(BaseModel):
    handle: str
    display_name: str
    bio: str | None
    avatar_media_id: UUID | None
    follower_count: int
    following_count: int
    post_count: int

    @classmethod
    def of(cls, view: ProfileView) -> ProfileOut:
        return cls(
            handle=view.handle,
            display_name=view.display_name,
            bio=view.bio,
            avatar_media_id=view.avatar_media_id,
            follower_count=view.follower_count,
            following_count=view.following_count,
            post_count=view.post_count,
        )


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=80)
    bio: str | None = Field(default=None, max_length=280)


class ActivityItemOut(BaseModel):
    kind: str
    actor_handle: str
    target_id: str
    detail: str | None
    created_at: datetime

    @classmethod
    def of(cls, item: ActivityItem) -> ActivityItemOut:
        return cls(
            kind=item.kind,
            actor_handle=item.actor_handle,
            target_id=item.target_id,
            detail=item.detail,
            created_at=item.created_at,
        )


class ActivityOut(BaseModel):
    items: list[ActivityItemOut]


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: Literal["post", "comment", "tip"]
    target_id: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(default=None, max_length=500)


class ReportOut(BaseModel):
    id: UUID
    target_type: str
    target_id: str
    hidden: bool
    idempotent_replay: bool

    @classmethod
    def of(cls, view: ReportView) -> ReportOut:
        return cls(
            id=view.id,
            target_type=view.target_type,
            target_id=view.target_id,
            hidden=view.hidden,
            idempotent_replay=view.idempotent_replay,
        )


class CommentsOut(BaseModel):
    comments: list[CommentOut]
