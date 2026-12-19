# 023. Creator tips (Tuza): orchestration over P2P transfers and STK top-ups

- Status: Accepted
- Date: 2026-12-16

## Context

Tuza demonstrates how a social platform in Kenya can support direct fan-to-creator tipping with in-platform wallets without holding its own Central Bank of Kenya (CBK) Payment Service Provider licence. In production, customer wallets, M-PESA float, KYC/AML controls, and settlement would be held and operated by a CBK-licensed partner (a licensed PSP or bank), while the social platform acts as the front-end orchestrator calling that partner's API.

This repository is a **simulation** of that architecture running against the Daraja sandbox and local mock rail. It is **not** a CBK-licensed payment service and **moves no real money**.

## Decision

- **Claim first, then run side effects.** `create_tip` inserts a `pending` row in `tips` (with `request_hash`, `source`, amounts, normalized `phone_e164`, and `provider`) in its own committed transaction guarded by `UNIQUE (fan_user_id, idempotency_key)`. A concurrent or replayed request with the same key hits that unique constraint and either replays or raises `IdempotencyConflict` (409) before any transfer or STK Push runs.
- **A tip is an ordinary P2P transfer.** Wallet-funded tips call `transfers.service.send` with a deterministic idempotency key (`tip:{tip_id}`) derived from `uuid5(TIP_NS, f"{fan_user_id}:{idempotency_key}")`. On `InsufficientFunds`, the claimed tip is marked `failed` with `failure_reason` and `InsufficientFunds` is re-raised (422). There is no new ledger posting code; the existing double-entry, tamper-evident ledger and P2P fee schedule apply unchanged.
- **An M-PESA tip is a top-up followed by a transfer.** `create_tip` quotes the P2P fee via `quote_p2p`, rounds `total_cents` up to a whole shilling (`topup_amount_cents`), claims the `pending` row, starts an STK Push via `payments.topups.start_topup` (`idempotency_key=f"tip:{tip_id}:topup"`), and attaches `topup_id`.
- **Resumable, idempotent settlement on poll.** Every `GET /v1/tips/{id}` runs `settle_tip`, which can resume a crashed pending wallet tip (`send` with `tip:{tip.id}`) or a pending M-PESA tip missing `topup_id` (`start_topup` with `tip:{tip.id}:topup` using the persisted phone and provider). For M-PESA tips, `settle_tip` calls `resolve_topup` outside any database transaction; once the top-up succeeds (or has a `journal_entry_id`), it calls `transfers.service.send` with `tip:{tip.id}`, locks the tip row (`SELECT ... FOR UPDATE`), and marks it `confirmed`. Before marking a pending M-PESA tip `failed`, `settle_tip` locks the tip and re-checks the top-up status under the lock. If a failed M-PESA tip's top-up later succeeds (late credit), `settle_tip` runs the same deterministic `send` and transitions that tip from `failed` to `confirmed` (the only allowed `failed -> confirmed` path).
- **Static feed and cash-out.** Creator posts live as a static tuple (`xmoney.tips.feed`) keyed to seeded creator handles (`@shiku_cooks`, `@nairobi_lens`). Creators view confirmed earnings at `GET /v1/creator/earnings` and withdraw through the existing B2C cash-out flow (ADR 013), manually or automatically via [ADR 026](026-automatic-creator-payout.md).

## Consequences

- Every tip preserves the ledger's zero-sum trial balance and inherits existing fee schedules, rate limits, and idempotency guarantees.
- Whole-shilling rounding on M-PESA tips can leave up to KES 0.99 of remainder in the fan's wallet after the transfer and fee are debited.

## Known gaps

- **No wallet reservation on top-up credit.** Credited top-up funds sit in the fan's wallet until `settle_tip` runs on poll; if the fan spends those funds before settlement, `send` raises `InsufficientFunds` and the tip remains `pending` (a production system would reserve the credited funds and trigger settlement from the callback via the outbox).
- **No fee pinning across settlement.** The P2P fee is quoted at creation to size the M-PESA top-up, then re-quoted by `transfers.service.send` at settlement; a changed fee waiver or schedule between creation and settlement can leave an M-PESA tip `pending`.
- **Whole-shilling tips.** Requiring whole-shilling amounts (`amount_cents % 100 == 0`) for both wallet and M-PESA tips is a product choice, not a ledger constraint.
- **No creator wallet reservation for automatic payouts.** Automatic payouts ([ADR 026](026-automatic-creator-payout.md)) run asynchronously via the outbox; if a creator spends or manually cashes out their balance before the payout job runs, `start_cashout` retries with backoff and eventually marks the payout `failed` in the DLQ.
- **No reservation before automatic creator payout.** Optional instant/batch payout (ADR 026) debits the creator wallet via the same B2C hold path as manual cash-out; a manual cash-out or spend can leave insufficient balance until retries exhaust.

## Alternatives considered

- **A separate tip ledger.** Rejected because duplicating double-entry posting logic risks balance drift and splits wallet history and reconciliation.
- **STK Push paid directly to the creator's M-PESA phone.** Rejected because it bypasses in-platform wallets, prevents instant wallet-to-wallet tipping, and requires immediate per-tip B2C payouts instead of letting creators accumulate balance and cash out on demand.
