"""Social tables. Posts are keyed by handle so a seed post can exist before its creator."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from xmoney.db import Base


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (
        CheckConstraint("char_length(id) BETWEEN 1 AND 40", name="ck_posts_id_len"),
        CheckConstraint("char_length(caption) BETWEEN 1 AND 500", name="ck_posts_caption_len"),
        Index("ix_posts_posted_at", "posted_at", "id"),
        Index("ix_posts_creator_handle", "creator_handle"),
        {
            "comment": (
                "Creator posts. creator_handle is not a users FK so seed posts can exist "
                "before the creator is registered."
            )
        },
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    creator_handle: Mapped[str] = mapped_column(String(20), nullable=False)
    caption: Mapped[str] = mapped_column(String(500), nullable=False)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PostLike(Base):
    __tablename__ = "post_likes"
    __table_args__ = (
        UniqueConstraint("user_id", "post_id", name="uq_post_likes_user_post"),
        Index("ix_post_likes_post_id", "post_id"),
        {"comment": "One like per signed-in user per post."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_post_likes_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    post_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("posts.id", name="fk_post_likes_post_id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Comment(Base):
    __tablename__ = "comments"
    __table_args__ = (
        CheckConstraint("char_length(body) BETWEEN 1 AND 500", name="ck_comments_body_len"),
        Index("ix_comments_post_id", "post_id"),
        {"comment": "Comments on posts. hidden_at removes a comment from public reads."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    post_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("posts.id", name="fk_comments_post_id", ondelete="RESTRICT"),
        nullable=False,
    )
    author_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_comments_author_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Follow(Base):
    __tablename__ = "follows"
    __table_args__ = (
        UniqueConstraint(
            "follower_user_id", "followee_user_id", name="uq_follows_follower_followee"
        ),
        CheckConstraint(
            "follower_user_id <> followee_user_id",
            name="ck_follows_not_self",
        ),
        Index("ix_follows_followee_user_id", "followee_user_id"),
        {"comment": "Directed follows between registered users."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    follower_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_follows_follower_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    followee_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_follows_followee_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 80",
            name="ck_profiles_display_name_len",
        ),
        CheckConstraint(
            "bio IS NULL OR char_length(bio) <= 280",
            name="ck_profiles_bio_len",
        ),
        {"comment": "Public profile fields. The shared @amina demo profile cannot be edited."},
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_profiles_user_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    display_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    bio: Mapped[str | None] = mapped_column(String(280), nullable=True)
    avatar_media_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Media(Base):
    __tablename__ = "media"
    __table_args__ = (
        CheckConstraint("byte_size >= 0", name="ck_media_byte_size"),
        {"comment": "Photo bytes for a later upload PR. This PR creates the table only."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    owner_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_media_owner_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    post_id: Mapped[str | None] = mapped_column(
        String(40),
        ForeignKey("posts.id", name="fk_media_post_id", ondelete="RESTRICT"),
        nullable=True,
    )
    content_type: Mapped[str] = mapped_column(String(80), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ContentReport(Base):
    __tablename__ = "content_reports"
    __table_args__ = (
        UniqueConstraint(
            "reporter_user_id",
            "target_type",
            "target_id",
            name="uq_content_reports_reporter_target",
        ),
        CheckConstraint(
            "target_type IN ('post', 'comment', 'tip')",
            name="ck_content_reports_target_type",
        ),
        Index("ix_content_reports_target", "target_type", "target_id"),
        {"comment": "One report per account per target. Three distinct reports hide the target."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    reporter_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", name="fk_content_reports_reporter_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    target_type: Mapped[str] = mapped_column(String(20), nullable=False)
    target_id: Mapped[str] = mapped_column(String(40), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
