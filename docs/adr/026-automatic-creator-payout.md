# 026. Automatic creator payout per settled tip (instant and batch)

- Status: Accepted
- Date: 2026-12-19

## Context

In [ADR 023](023-creator-tips.md), confirmed creator tips stayed in the creator's Tuza wallet until the creator manually initiated a B2C cash-out from `/earnings`. Creators often want settled tips swept automatically to M-PESA—either immediately after each tip settles (`instant`) or consolidated in scheduled runs (`batch`)—without coupling tip confirmation to external payment-rail availability or duplicating ledger/B2C code.

As with the rest of Tuza, this is a **sandbox prototype** running against the Daraja sandbox or local mock rail. It is **not** a CBK-licensed payment service and **moves no real money**.

## Decision

- **Per-creator settings in `creator_payout_settings` (migration `0020_tip_payouts`).** Each creator defaults to `manual` (no row required) and can switch to `instant` or `batch` with an optional M-PESA phone override (`phone_e164`) via `GET`/`PUT /v1/creator/payout-settings` (authenticated by the creator's own session only). `auto_since` records when automatic payouts were enabled and clears when returning to `manual`.
- **Transactional enqueue on tip confirmation, never `start_cashout` inline.** Inside `_confirm_tip`'s transaction, `enqueue_tip_payout_in_txn` locks `creator_payout_settings` `FOR UPDATE`, snapshots the creator's destination phone, assigns the `tip_payouts.id` UUID in Python before insert, and inserts the row with `ON CONFLICT (tip_id) DO NOTHING` (guaranteed at most one payout record per tip via `UNIQUE (tip_id)`).
  - In `instant` mode, `group_id = payout_id` and a `tip.payout` outbox job (`dedupe_key = tip.payout:{payout_id}`) is enqueued in the same transaction.
  - In `batch` mode, `group_id` stays `NULL` until `xmoney-tip-payouts sweep` (`sweep_batch`) groups ungrouped queued rows per `(creator_user_id, phone_e164)` under `cashout_cap_cents()`, assigns `group_id = lead.id`, and enqueues one `tip.payout` job per group.
  - Switching back to `manual` cancels ungrouped queued batch rows (`status = 'cancelled'`) so they are not swept after opting out.
- **Reuse the existing B2C cash-out path (`ADR 013`) in the outbox worker.** `dispatch_tip_payout` runs outside any tip-confirmation transaction, loads the group by `group_id = lead.id`, sums `amount_cents`, and calls `payments.cashouts.start_cashout` with deterministic `idempotency_key = tip-payout:{lead.id}`. It then marks the group `status = 'sent'` with `cashout_id` in a separate transaction. If the worker crashes between `start_cashout` and marking `sent`, retry replays the same `Cashout` without double-holding or double-paying.
- **Explicit failure semantics.** Permanent failures (`InvalidAmount` / over `cashout_cap_cents()`, `RailUnavailable`, `IdempotencyConflict`) commit `status = 'failed'` with `failure_reason` before raising `PermanentFailure` so the job goes straight to the dead-letter queue. `InsufficientFunds` (for example, if the creator already spent their wallet balance before the worker ran) retries with outbox exponential backoff until `max_attempts`, then commits `failed` and moves to the DLQ.
- **Live payout status on `/earnings`.** `GET /v1/creator/earnings` outer-joins `tip_payouts` and `cashouts` and computes `effective_status` (`queued`, `cancelled`, `failed`, or the linked cash-out's live state: `initiated`, `pending`, `succeeded`, `failed`, `expired`).

## Consequences

- Tip confirmation stays fast and atomic: a slow or unavailable M-PESA B2C rail never blocks fan tips from settling in the tamper-evident double-entry ledger.
- Every automatic payout inherits existing B2C holds, settlement/release callbacks, idempotency, caps (`cashout_cap_cents()`), and reconciliation without new ledger posting logic.
- Batch mode consolidates multiple tips for the same creator and phone into a single B2C call while keeping a 1:1 audit link from each `tip_id` to its `cashout_id`.
- **Known limits:** There is no per-tip wallet reservation between tip confirmation and `tip.payout` execution; if a creator spends or manually cashes out their balance before the worker runs, the automatic payout retries and eventually fails in the DLQ. Batch sweeps rely on an external scheduler invoking `xmoney-tip-payouts sweep`.

## Alternatives considered

- **Calling `start_cashout` inside `_confirm_tip`.** Rejected because holding the wallet and enqueueing B2C inside the tip-confirm transaction couples fan tip settlement to cash-out caps, creator wallet locks, and B2C rail configuration.
- **Paying creators directly from the fan's STK Push without crediting the creator wallet.** Rejected because it breaks the in-platform wallet model, splits ledger history, and cannot support batch consolidation or manual withdrawals.
- **One B2C call per tip even in batch mode.** Rejected because grouping by `(creator_user_id, phone_e164)` under `cashout_cap_cents()` models real batch settlement and avoids redundant B2C rail calls while preserving per-tip traceability via `tip_payouts.group_id`.
