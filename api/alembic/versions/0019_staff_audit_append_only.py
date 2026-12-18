"""Enforce append-only immutability on staff_audit_events.

Revision ID: 0019_staff_audit_append_only
Revises: 0018_tips
Create Date: 2026-12-18

Rows were append-only by application convention; UPDATE and DELETE were still
possible for any role with table privileges. TRUNCATE is refused unless the
session sets ``xmoney.allow_truncate = on``, which the test suite and demo
reset already do (see migration 0002 for the ledger pattern).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_staff_audit_append_only"
down_revision: str | None = "0018_tips"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE OR REPLACE FUNCTION xmoney_reject_staff_audit_mutation()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
              RAISE EXCEPTION 'staff_audit_events is append-only'
                USING ERRCODE = '55000';
            END;
            $$;
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE OR REPLACE FUNCTION xmoney_reject_staff_audit_truncate()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
              IF current_setting('xmoney.allow_truncate', true) = 'on' THEN
                RETURN NULL;
              END IF;
              RAISE EXCEPTION 'staff_audit_events cannot be truncated'
                USING ERRCODE = '55000';
            END;
            $$;
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TRIGGER staff_audit_events_immutable
            BEFORE UPDATE OR DELETE ON staff_audit_events
            FOR EACH ROW
            EXECUTE FUNCTION xmoney_reject_staff_audit_mutation();
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TRIGGER staff_audit_events_no_truncate
            BEFORE TRUNCATE ON staff_audit_events
            FOR EACH STATEMENT
            EXECUTE FUNCTION xmoney_reject_staff_audit_truncate();
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS staff_audit_events_no_truncate ON staff_audit_events")
    )
    op.execute(sa.text("DROP TRIGGER IF EXISTS staff_audit_events_immutable ON staff_audit_events"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS xmoney_reject_staff_audit_truncate()"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS xmoney_reject_staff_audit_mutation()"))
