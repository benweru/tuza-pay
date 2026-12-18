# 025. Append-only staff audit log enforced in Postgres

- Status: Accepted
- Date: 2026-12-18

> **Scope note:** This project is a simulation running on the Safaricom Daraja sandbox. It moves no real money and is not a licensed payment service.

## Context

[ADR 018](018-staff-console.md) requires every signed-in console action to write `staff_audit_events`, and describes the table as append-only. Until migration `0019_staff_audit_append_only`, enforcement was application convention only: any database role with `UPDATE`, `DELETE`, or `TRUNCATE` on the table could alter history without going through the API. The ledger already uses Postgres triggers for immutability ([ADR 002](002-ledger-design.md), migrations `0001` and `0002`). The panel README and `AGENTS.md` honestly withheld the label **tamper-evident** for the staff audit log until database enforcement existed.

## Decision

1. **Block row mutations.** Migration `0019_staff_audit_append_only` adds `xmoney_reject_staff_audit_mutation()` and trigger `staff_audit_events_immutable` (`BEFORE UPDATE OR DELETE FOR EACH ROW`), raising SQLSTATE `55000` with message `staff_audit_events is append-only`.
2. **Block truncate by default.** Function `xmoney_reject_staff_audit_truncate()` and trigger `staff_audit_events_no_truncate` (`BEFORE TRUNCATE FOR EACH STATEMENT`) follow the ledger pattern from `0002`: `TRUNCATE` is allowed only when the session sets `xmoney.allow_truncate = on`. The pytest teardown in `conftest.py` and `demo.reset()` already set that flag before truncating application tables.
3. **Test the enforcement.** `test_staff_audit_events_are_append_only` in `api/tests/test_console.py` records a real audit row through the console, then asserts `UPDATE`, `DELETE`, and unprivileged `TRUNCATE` fail while a later console action can still `INSERT`.
4. **Wording.** The log may be called **tamper-evident** in docs after this migration merges. It is not tamper-proof: a Postgres superuser or table owner can still drop triggers or disable them; there is no hash chain or off-site WORM archive in this slice.

## Consequences

- Operators and reviewers can point to the same trigger pattern used on ledger tables when explaining how staff actions are recorded.
- Test and demo resets keep working because they already set `xmoney.allow_truncate` before `TRUNCATE`.
- Hash-chaining, signed audit export, and external log shipping remain future work if a licensed deployment needs stronger non-repudiation.

## Alternatives considered

- **Application-only append-only (status quo).** Rejected. A mistaken migration, ad hoc SQL, or compromised DB credential could rewrite history without a code change.
- **Reuse `xmoney_reject_ledger_mutation()` on `staff_audit_events`.** Rejected. Different error messages and separate functions keep failures diagnosable; the ledger function message says `immutable ledger row`.
- **Cryptographic hash chain per row.** Deferred. Higher implementation cost; triggers alone satisfy the Dec 31 roadmap item and match the ledger’s tamper-evident bar for this prototype.
