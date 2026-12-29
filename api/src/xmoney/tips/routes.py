"""Creator feed, tipping, and earnings HTTP endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from xmoney.auth.deps import current_user, optional_user
from xmoney.auth.service import SessionUser
from xmoney.db import get_db
from xmoney.errors import NotAuthenticated
from xmoney.payments.deps import Rails, get_rails
from xmoney.ratelimit.deps import limit_by_user
from xmoney.ratelimit.service import SEND
from xmoney.social.service import list_feed
from xmoney.tips.feed import FeedPost
from xmoney.tips.models import TipSource
from xmoney.tips.service import (
    EarningLine,
    EarningsView,
    TipView,
    create_tip,
    creator_earnings,
    get_tip,
)

router = APIRouter(tags=["tips"])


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


class FeedOut(BaseModel):
    posts: list[FeedPostOut]
    next_cursor: str | None = None


class TipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    post_id: str = Field(examples=["post_shiku_pilau"])
    amount_cents: StrictInt = Field(examples=[10_000])
    source: Literal["wallet", "mpesa"] = Field(examples=["wallet"])
    phone: str | None = Field(default=None, examples=["+254712345000"])
    rail: str | None = Field(default=None, examples=["mock"])
    message: str | None = Field(default=None, max_length=140, examples=["Asante!"])


class TipOut(BaseModel):
    id: UUID
    status: str
    source: str
    post_id: str
    creator_handle: str
    fan_handle: str
    amount_cents: int
    fee_cents: int | None
    topup_id: UUID | None
    transfer_id: UUID | None
    failure_reason: str | None
    created_at: datetime
    confirmed_at: datetime | None
    idempotent_replay: bool

    @classmethod
    def of(cls, view: TipView) -> TipOut:
        return cls(
            id=view.id,
            status=view.status.value,
            source=view.source.value,
            post_id=view.post_id,
            creator_handle=view.creator_handle,
            fan_handle=view.fan_handle,
            amount_cents=view.amount_cents,
            fee_cents=view.fee_cents,
            topup_id=view.topup_id,
            transfer_id=view.transfer_id,
            failure_reason=view.failure_reason,
            created_at=view.created_at,
            confirmed_at=view.confirmed_at,
            idempotent_replay=view.idempotent_replay,
        )


class EarningLineOut(BaseModel):
    tip_id: UUID
    fan_handle: str
    post_id: str
    amount_cents: int
    confirmed_at: datetime
    payout_status: str | None = None

    @classmethod
    def of(cls, line: EarningLine) -> EarningLineOut:
        return cls(
            tip_id=line.tip_id,
            fan_handle=line.fan_handle,
            post_id=line.post_id,
            amount_cents=line.amount_cents,
            confirmed_at=line.confirmed_at,
            payout_status=line.payout_status,
        )


class EarningsOut(BaseModel):
    total_cents: int
    count: int
    recent: list[EarningLineOut]

    @classmethod
    def of(cls, view: EarningsView) -> EarningsOut:
        return cls(
            total_cents=view.total_cents,
            count=view.count,
            recent=[EarningLineOut.of(line) for line in view.recent],
        )


@router.get("/feed", response_model=FeedOut)
def read_feed(
    tab: Literal["for_you", "following"] | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=200),
    user: SessionUser | None = Depends(optional_user),
    session: Session = Depends(get_db),
) -> FeedOut:
    """List visible creator posts. No query returns every visible post in the current shape."""
    if tab == "following" and user is None:
        raise NotAuthenticated("sign in first")
    page = list_feed(
        session,
        tab=tab,
        limit=limit,
        cursor=cursor,
        viewer_user_id=user.user_id if user is not None else None,
    )
    return FeedOut(
        posts=[FeedPostOut.of(post) for post in page.posts],
        next_cursor=page.next_cursor,
    )


@router.post(
    "/tips",
    response_model=TipOut,
    status_code=201,
    responses={200: {"model": TipOut, "description": "Idempotent replay"}},
    dependencies=[Depends(limit_by_user(SEND))],
)
def start_tip(
    body: TipIn,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
    rails: Rails = Depends(get_rails),
) -> JSONResponse:
    """Tip a creator's post from wallet balance or M-PESA STK Push."""
    view = create_tip(
        session,
        rails,
        fan_user_id=user.user_id,
        fan_handle=user.handle,
        fan_wallet_id=user.wallet_account_id,
        fan_phone=user.phone_e164,
        post_id=body.post_id,
        amount_cents=body.amount_cents,
        source=TipSource(body.source),
        idempotency_key=idempotency_key,
        phone=body.phone,
        rail=body.rail,
        message=body.message,
    )
    return JSONResponse(
        status_code=200 if view.idempotent_replay else 201,
        content=TipOut.of(view).model_dump(mode="json"),
    )


@router.get("/tips/{tip_id}", response_model=TipOut)
def read_tip(
    tip_id: UUID,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
    rails: Rails = Depends(get_rails),
) -> TipOut:
    """Read tip status. Pending M-PESA tips are resolved and settled on poll."""
    return TipOut.of(get_tip(session, rails, tip_id=tip_id, user_id=user.user_id))


@router.get("/creator/earnings", response_model=EarningsOut)
def read_creator_earnings(
    limit: int = Query(default=20, ge=1, le=100),
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> EarningsOut:
    """Confirmed tip totals and recent tips for the signed-in creator."""
    return EarningsOut.of(creator_earnings(session, creator_user_id=user.user_id, limit=limit))
