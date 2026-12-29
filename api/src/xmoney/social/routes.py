"""Social HTTP endpoints. Writes need a session and share the social rate limit."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from xmoney.auth.deps import current_user, optional_user
from xmoney.auth.service import SessionUser
from xmoney.db import get_db
from xmoney.ratelimit.deps import limit_by_user
from xmoney.ratelimit.service import SOCIAL_WRITE
from xmoney.social.schemas import (
    ActivityItemOut,
    ActivityOut,
    CommentIn,
    CommentOut,
    CommentsOut,
    FeedPostOut,
    PostDetailOut,
    PostIn,
    ProfileIn,
    ProfileOut,
    ReportIn,
    ReportOut,
)
from xmoney.social.service import (
    create_comment,
    create_post,
    delete_own_comment,
    delete_own_post,
    follow_handle,
    hide_comment_as_creator,
    hide_tip_message_as_creator,
    like_post,
    list_activity,
    list_comments,
    read_post,
    read_profile,
    report_content,
    unfollow_handle,
    unlike_post,
    update_own_profile,
)

router = APIRouter(tags=["social"])
_WRITE = [Depends(limit_by_user(SOCIAL_WRITE))]


@router.get("/posts/{post_id}", response_model=PostDetailOut)
def get_one_post(
    post_id: str,
    user: SessionUser | None = Depends(optional_user),
    session: Session = Depends(get_db),
) -> PostDetailOut:
    """Read one visible post, its comments, and confirmed public tip messages."""
    viewer = user.user_id if user is not None else None
    return PostDetailOut.of(read_post(session, post_id, viewer_user_id=viewer))


@router.post("/posts", response_model=FeedPostOut, status_code=201, dependencies=_WRITE)
def start_post(
    body: PostIn,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> FeedPostOut:
    """Create a caption-only post. Image fields are rejected."""
    return FeedPostOut.of(create_post(session, creator_handle=user.handle, caption=body.caption))


@router.delete("/posts/{post_id}", status_code=204, dependencies=_WRITE)
def remove_own_post(
    post_id: str,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    """Hide a post the signed-in author wrote. Hidden posts stay hidden."""
    delete_own_post(session, post_id=post_id, actor_handle=user.handle)
    return Response(status_code=204)


@router.get("/posts/{post_id}/comments", response_model=CommentsOut)
def get_comments(post_id: str, session: Session = Depends(get_db)) -> CommentsOut:
    """List visible comments on a visible post."""
    return CommentsOut(comments=[CommentOut.of(item) for item in list_comments(session, post_id)])


@router.post(
    "/posts/{post_id}/comments",
    response_model=CommentOut,
    status_code=201,
    dependencies=_WRITE,
)
def start_comment(
    post_id: str,
    body: CommentIn,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> CommentOut:
    return CommentOut.of(
        create_comment(
            session,
            post_id=post_id,
            author_user_id=user.user_id,
            author_handle=user.handle,
            body=body.body,
        )
    )


@router.delete("/comments/{comment_id}", status_code=204, dependencies=_WRITE)
def remove_own_comment(
    comment_id: UUID,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    delete_own_comment(session, comment_id=comment_id, actor_user_id=user.user_id)
    return Response(status_code=204)


@router.post("/comments/{comment_id}/hide", status_code=204, dependencies=_WRITE)
def creator_hide_comment(
    comment_id: UUID,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    """Let the post creator hide a comment on their post."""
    hide_comment_as_creator(session, comment_id=comment_id, creator_handle=user.handle)
    return Response(status_code=204)


@router.post("/tips/{tip_id}/hide", status_code=204, dependencies=_WRITE)
def creator_hide_tip_message(
    tip_id: UUID,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    """Let the creator hide a public tip message on their post."""
    hide_tip_message_as_creator(session, tip_id=tip_id, creator_user_id=user.user_id)
    return Response(status_code=204)


@router.post("/posts/{post_id}/likes", status_code=204, dependencies=_WRITE)
def start_like(
    post_id: str,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    like_post(session, post_id=post_id, user_id=user.user_id)
    return Response(status_code=204)


@router.delete("/posts/{post_id}/likes", status_code=204, dependencies=_WRITE)
def remove_like(
    post_id: str,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    unlike_post(session, post_id=post_id, user_id=user.user_id)
    return Response(status_code=204)


@router.post("/follows/{handle}", status_code=204, dependencies=_WRITE)
def start_follow(
    handle: str,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    follow_handle(session, follower_user_id=user.user_id, handle=handle)
    return Response(status_code=204)


@router.delete("/follows/{handle}", status_code=204, dependencies=_WRITE)
def remove_follow(
    handle: str,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    unfollow_handle(session, follower_user_id=user.user_id, handle=handle)
    return Response(status_code=204)


@router.get("/profiles/{handle}", response_model=ProfileOut)
def get_profile(handle: str, session: Session = Depends(get_db)) -> ProfileOut:
    return ProfileOut.of(read_profile(session, handle))


@router.put("/profiles/me", response_model=ProfileOut, dependencies=_WRITE)
def edit_own_profile(
    body: ProfileIn,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> ProfileOut:
    return ProfileOut.of(
        update_own_profile(
            session,
            user_id=user.user_id,
            handle=user.handle,
            display_name=body.display_name,
            bio=body.bio,
        )
    )


@router.get("/activity", response_model=ActivityOut)
def get_activity(
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> ActivityOut:
    """Recent likes, comments, follows, and tips for the signed-in user."""
    items = list_activity(session, user_id=user.user_id)
    return ActivityOut(items=[ActivityItemOut.of(item) for item in items])


@router.post("/reports", response_model=ReportOut, status_code=201, dependencies=_WRITE)
def start_report(
    body: ReportIn,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> ReportOut:
    return ReportOut.of(
        report_content(
            session,
            reporter_user_id=user.user_id,
            target_type=body.target_type,
            target_id=body.target_id,
            reason=body.reason,
        )
    )
