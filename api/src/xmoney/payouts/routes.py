"""Creator payout settings HTTP endpoints (signed-in creator session only)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from xmoney.auth.deps import current_user
from xmoney.auth.service import SessionUser
from xmoney.db import get_db
from xmoney.payouts.models import PayoutMode
from xmoney.payouts.service import PayoutSettingsView, get_settings_view, set_mode

router = APIRouter(tags=["payouts"])


class PayoutSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["manual", "instant", "batch"] = Field(examples=["instant"])
    phone: str | None = Field(default=None, examples=["+254711444000"])


class PayoutSettingsOut(BaseModel):
    mode: Literal["manual", "instant", "batch"]
    phone_e164: str | None
    effective_phone_e164: str
    auto_since: datetime | None
    updated_at: datetime | None

    @classmethod
    def of(cls, view: PayoutSettingsView) -> PayoutSettingsOut:
        mode: Literal["manual", "instant", "batch"]
        if view.mode is PayoutMode.INSTANT:
            mode = "instant"
        elif view.mode is PayoutMode.BATCH:
            mode = "batch"
        else:
            mode = "manual"
        return cls(
            mode=mode,
            phone_e164=view.phone_e164,
            effective_phone_e164=view.effective_phone_e164,
            auto_since=view.auto_since,
            updated_at=view.updated_at,
        )


@router.get("/creator/payout-settings", response_model=PayoutSettingsOut)
def read_payout_settings(
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> PayoutSettingsOut:
    """Read the signed-in creator's automatic tip payout preference."""
    return PayoutSettingsOut.of(get_settings_view(session, user_id=user.user_id))


@router.put("/creator/payout-settings", response_model=PayoutSettingsOut)
def write_payout_settings(
    body: PayoutSettingsIn,
    user: SessionUser = Depends(current_user),
    session: Session = Depends(get_db),
) -> PayoutSettingsOut:
    """Update the signed-in creator's automatic tip payout mode and optional M-PESA phone."""
    view = set_mode(
        session,
        user_id=user.user_id,
        mode=PayoutMode(body.mode),
        phone=body.phone,
    )
    return PayoutSettingsOut.of(view)
