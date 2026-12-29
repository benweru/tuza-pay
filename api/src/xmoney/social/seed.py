"""Demo social seed: profiles, the four feed posts, and one confirmed tip message."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from xmoney.db import release_read_transaction
from xmoney.identity.models import User
from xmoney.social.models import Post, Profile
from xmoney.tips.feed import POSTS
from xmoney.tips.models import Tip, TipStatus

SEED_TIP_MESSAGE = "Asante sana for this pilau recipe."
_SEED_TIP_POST_ID = "post_shiku_pilau"


def insert_seed_posts(session: Session) -> None:
    """Insert the four seed posts if they are missing. Used by tests and the demo seed."""
    release_read_transaction(session)
    with session.begin():
        _insert_missing_posts(session)


def seed_social(session: Session) -> None:
    """Insert missing demo profiles and posts, then fill the seed tip message if that tip exists."""
    release_read_transaction(session)
    with session.begin():
        _insert_missing_profiles(session)
        _insert_missing_posts(session)
        _fill_seed_tip_message(session)


def _insert_missing_posts(session: Session) -> None:
    for item in POSTS:
        if session.get(Post, item.id) is None:
            session.add(
                Post(
                    id=item.id,
                    creator_handle=item.creator_handle,
                    caption=item.caption,
                    posted_at=item.posted_at,
                )
            )


def _insert_missing_profiles(session: Session) -> None:
    users = session.scalars(select(User)).all()
    for user in users:
        if session.get(Profile, user.id) is None:
            session.add(Profile(user_id=user.id, display_name=user.handle, bio=None))


def _fill_seed_tip_message(session: Session) -> None:
    """Write the seed message only onto amina's seed tip, never a visitor tip."""
    amina_id = session.scalar(select(User.id).where(User.handle == "amina"))
    if amina_id is None:
        return
    tip = session.scalar(
        select(Tip).where(
            Tip.fan_user_id == amina_id,
            Tip.idempotency_key == "seed:tip:1",
            Tip.post_id == _SEED_TIP_POST_ID,
            Tip.status == TipStatus.CONFIRMED.value,
        )
    )
    if tip is None or tip.message:
        return
    tip.message = SEED_TIP_MESSAGE
