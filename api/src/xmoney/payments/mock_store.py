"""The mock's own payment records, in Postgres, so a restart does not lose them.

This is M-PESA's side of the comparison. Only the mock writes it when it takes a
push (and the demo seed, for history that never went through a push). The top-up
and ledger code never read or write it, so recon still compares two separate records.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from xmoney.payments.daraja_mock import StkRecord
from xmoney.payments.models import MockPayment
from xmoney.payments.provider import Outcome


class MockPaymentStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._sessions = session_factory

    def add(self, record: StkRecord) -> StkRecord:
        """Save a push. If its idempotency key is already taken, return that payment instead."""
        now = datetime.now(UTC)
        with self._sessions() as session, session.begin():
            added = session.scalar(
                insert(MockPayment)
                .values(
                    checkout_request_id=record.checkout_request_id,
                    merchant_request_id=record.merchant_request_id,
                    idempotency_key=record.idempotency_key,
                    fingerprint=record.fingerprint,
                    phone=record.phone,
                    amount_shillings=record.amount_shillings,
                    callback_url=record.callback_url,
                    outcome=record.outcome.value,
                    receipt=record.receipt,
                    drop_callback=record.drop_callback,
                    created_at=now,
                    completes_at=now + timedelta(seconds=record.completes_at - time.monotonic()),
                )
                .on_conflict_do_nothing(index_elements=[MockPayment.idempotency_key])
                .returning(MockPayment.checkout_request_id)
            )
        if added is not None:
            return record
        assert record.idempotency_key is not None
        existing = self.by_key(record.idempotency_key)
        assert existing is not None
        return existing

    def by_key(self, idempotency_key: str) -> StkRecord | None:
        return self._one(MockPayment.idempotency_key == idempotency_key)

    def by_checkout(self, checkout_request_id: str) -> StkRecord | None:
        return self._one(MockPayment.checkout_request_id == checkout_request_id)

    def by_receipt(self, receipt: str) -> StkRecord | None:
        return self._one(MockPayment.receipt == receipt)

    def all(self) -> list[StkRecord]:
        query = select(MockPayment).order_by(
            MockPayment.created_at, MockPayment.checkout_request_id
        )
        with self._sessions() as session:
            return [_record(row) for row in session.scalars(query)]

    def _one(self, where: ColumnElement[bool]) -> StkRecord | None:
        with self._sessions() as session:
            row = session.scalar(select(MockPayment).where(where))
            return _record(row) if row is not None else None


def _record(row: MockPayment) -> StkRecord:
    remaining = (row.completes_at - datetime.now(UTC)).total_seconds()
    return StkRecord(
        idempotency_key=row.idempotency_key,
        fingerprint=row.fingerprint,
        merchant_request_id=row.merchant_request_id,
        checkout_request_id=row.checkout_request_id,
        phone=row.phone,
        amount_shillings=row.amount_shillings,
        callback_url=row.callback_url,
        outcome=Outcome(row.outcome),
        completes_at=time.monotonic() + remaining,
        receipt=row.receipt,
        drop_callback=row.drop_callback,
    )
