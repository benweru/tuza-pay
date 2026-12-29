"""Social posts, likes, comments, follows, profiles, media, and reports.

Revision ID: 0022_social
Revises: 0021_daraja_mock_payments
Create Date: 2026-12-29

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022_social"
down_revision: str | None = "0021_daraja_mock_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "posts",
        sa.Column("id", sa.String(length=40), primary_key=True),
        sa.Column("creator_handle", sa.String(length=20), nullable=False),
        sa.Column("caption", sa.String(length=500), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("char_length(id) BETWEEN 1 AND 40", name="ck_posts_id_len"),
        sa.CheckConstraint("char_length(caption) BETWEEN 1 AND 500", name="ck_posts_caption_len"),
        comment=(
            "Creator posts. creator_handle is not a users FK so seed posts can exist "
            "before the creator is registered."
        ),
    )
    op.create_index("ix_posts_posted_at", "posts", ["posted_at", "id"])
    op.create_index("ix_posts_creator_handle", "posts", ["creator_handle"])

    op.create_table(
        "post_likes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("post_id", sa.String(length=40), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_post_likes_user_id", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name="fk_post_likes_post_id", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("user_id", "post_id", name="uq_post_likes_user_post"),
        comment="One like per signed-in user per post.",
    )
    op.create_index("ix_post_likes_post_id", "post_likes", ["post_id"])

    op.create_table(
        "comments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("post_id", sa.String(length=40), nullable=False),
        sa.Column("author_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("body", sa.String(length=500), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("char_length(body) BETWEEN 1 AND 500", name="ck_comments_body_len"),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name="fk_comments_post_id", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["author_user_id"],
            ["users.id"],
            name="fk_comments_author_user_id",
            ondelete="RESTRICT",
        ),
        comment="Comments on posts. hidden_at removes a comment from public reads.",
    )
    op.create_index("ix_comments_post_id", "comments", ["post_id"])

    op.create_table(
        "follows",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("follower_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("followee_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "follower_user_id <> followee_user_id",
            name="ck_follows_not_self",
        ),
        sa.ForeignKeyConstraint(
            ["follower_user_id"],
            ["users.id"],
            name="fk_follows_follower_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["followee_user_id"],
            ["users.id"],
            name="fk_follows_followee_user_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "follower_user_id", "followee_user_id", name="uq_follows_follower_followee"
        ),
        comment="Directed follows between registered users.",
    )
    op.create_index("ix_follows_followee_user_id", "follows", ["followee_user_id"])

    op.create_table(
        "profiles",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("display_name", sa.String(length=80), nullable=True),
        sa.Column("bio", sa.String(length=280), nullable=True),
        sa.Column("avatar_media_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 80",
            name="ck_profiles_display_name_len",
        ),
        sa.CheckConstraint(
            "bio IS NULL OR char_length(bio) <= 280",
            name="ck_profiles_bio_len",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_profiles_user_id", ondelete="RESTRICT"
        ),
        comment="Public profile fields. The shared @amina demo profile cannot be edited.",
    )

    op.create_table(
        "media",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("post_id", sa.String(length=40), nullable=True),
        sa.Column("content_type", sa.String(length=80), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("byte_size >= 0", name="ck_media_byte_size"),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_media_owner_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name="fk_media_post_id", ondelete="RESTRICT"
        ),
        comment="Photo bytes for a later upload PR. This PR creates the table only.",
    )

    op.create_table(
        "content_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("reporter_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(length=20), nullable=False),
        sa.Column("target_id", sa.String(length=40), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "target_type IN ('post', 'comment', 'tip')",
            name="ck_content_reports_target_type",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_user_id"],
            ["users.id"],
            name="fk_content_reports_reporter_user_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "reporter_user_id",
            "target_type",
            "target_id",
            name="uq_content_reports_reporter_target",
        ),
        comment="One report per account per target. Three distinct reports hide the target.",
    )
    op.create_index("ix_content_reports_target", "content_reports", ["target_type", "target_id"])

    op.add_column("tips", sa.Column("message", sa.String(length=140), nullable=True))
    op.add_column("tips", sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_tips_message_len",
        "tips",
        "message IS NULL OR char_length(message) <= 140",
    )


def downgrade() -> None:
    op.drop_constraint("ck_tips_message_len", "tips", type_="check")
    op.drop_column("tips", "hidden_at")
    op.drop_column("tips", "message")
    op.drop_index("ix_content_reports_target", table_name="content_reports")
    op.drop_table("content_reports")
    op.drop_table("media")
    op.drop_table("profiles")
    op.drop_index("ix_follows_followee_user_id", table_name="follows")
    op.drop_table("follows")
    op.drop_index("ix_comments_post_id", table_name="comments")
    op.drop_table("comments")
    op.drop_index("ix_post_likes_post_id", table_name="post_likes")
    op.drop_table("post_likes")
    op.drop_index("ix_posts_creator_handle", table_name="posts")
    op.drop_index("ix_posts_posted_at", table_name="posts")
    op.drop_table("posts")
