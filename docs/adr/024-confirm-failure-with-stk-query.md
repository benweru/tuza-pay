# 024. Confirm an STK failure with STK Query before failing a top-up

- Status: Accepted
- Date: 2026-12-17

> **Scope note:** This project is a simulation running on the Safaricom Daraja sandbox. It moves no real money and is not a licensed payment service.

## Context

[ADR 009](009-stk-query-before-credit.md) stopped forged success callbacks from minting wallet value by recording `ResultCode 0` callbacks and requiring Daraja STK Push Query (`stk_query`) to confirm payment before crediting the ledger. However, `_ingest_callback` still applied any non-zero `ResultCode` immediately and marked the top-up `failed`. Because `resolve_topup` does not re-query a `failed` row, anyone holding the shared callback URL token could send a forged failure callback and block a genuine customer payment from being credited (critique finding 1 in `docs/critique/m2-stk-query-confirm.md`).

We also need a clear rule for what counts as a definitive failure from STK Query, so transient errors or ambiguous codes do not prematurely mark a paid top-up as `failed`.

## Decision

1. **Record failure callbacks; confirm with STK Query.** `_ingest_callback` treats a non-zero callback the same way as a success callback: duplicate callbacks of the same polarity (success or failure) are logged as `duplicate`; the first one is logged as `recorded` and `handle_stk_callback` immediately calls `_confirm_with_query` outside the database transaction.
2. **Only definitive STK Query failure codes transition `pending -> failed`.** `resolve_topup` applies a query answer only when `ResultCode == 0` (success) or when `ResultCode` is in `DEFINITIVE_FAILURE_CODES = {1, 1032, 1037, 2001}`:
   - `1` — insufficient funds
   - `1032` — cancelled by user
   - `1037` — DS timeout / handset unreachable
   - `2001` — wrong PIN
   Code `1019` is intentionally excluded because it is not a terminal STK Query failure code. Daraja's "still processing" response (HTTP error `500.001.1001`) leaves the payment unresolved (`pending`) for retry by the stale resolver or polling without logging a warning. Unknown result codes and caught provider or transport errors (`ProviderError`, `httpx.HTTPError`) are logged as warnings and likewise leave the top-up `pending`.
3. **Initial push refusals are unchanged.** `_record_refusal` still transitions `initiated -> failed` immediately when Daraja refuses the STK Push itself before a `CheckoutRequestID` exists. There is nothing to query in that case, and it is not an STK Query result.
4. **Give-up goes to `expired`, never `failed`.** If no definitive query answer arrives before `STK_EXPIRE_AFTER_SECONDS` (and no success callback was recorded), `resolve_topup` transitions the top-up to `expired` with description `"No answer from M-PESA before the top-up expired"`. Once `expired`, `resolve_topup` applies only `ResultCode 0` (crediting the wallet via `expired -> succeeded`) and ignores non-zero query codes so the top-up remains `expired`.
5. **Reconciliation and suspense stay as built.** Reconciliation's `_pending_paid` (`api/src/xmoney/recon/service.py`) queries non-succeeded top-ups that have a `CheckoutRequestID` and appends a `MISSING_ON_LEDGER` break when STK Query reports success. It does not raise an exception, does not post suspense, and does not credit the wallet automatically; operators resolve those breaks through the existing suspense workflow ([ADR 016](016-suspense.md), [ADR 020](020-recon-suspense-glue.md)).
6. **Ledger and locking invariants stay unchanged.** `_apply`, `post_entry_in_transaction`, the `topup:{id}` idempotency key, row locking (`SELECT ... FOR UPDATE` on the top-up), `state.ALLOWED`, and the transactional outbox are untouched. No database migration is needed.

## Consequences

- A forged failure callback with the valid URL token can no longer fail a paid top-up on its own: when STK Query reports `ResultCode 0` before any definitive failure commits, the wallet is credited once.
- Credit is not guaranteed in every race or late-reversal edge case because `failed` is final in `state.ALLOWED` and the Postgres transition trigger:
  - If a competing resolver commits a definitive failure (`pending -> failed`) first, a concurrent paid STK Query answer is ignored.
  - A later paid answer from M-PESA cannot reopen an already-`failed` row either (`failed -> succeeded` is disallowed).
  - In both cases, reconciliation's `_pending_paid` flags the discrepancy as a `MISSING_ON_LEDGER` break for operator resolution via the suspense workflow ([ADR 016](016-suspense.md), [ADR 020](020-recon-suspense-glue.md)). Direct crediting from `failed` would require a dedicated migration and state-machine change.
- Genuine failures require one extra outbound STK Query call before transitioning to `failed`, matching the existing cost of confirming a success callback.
- If Daraja is unreachable when a failure callback arrives, the top-up remains `pending` until a later poll or stale-resolver run gets a definitive answer, or until it reaches `expired`.
- Dependent tips behave differently for expiry versus a query-confirmed failure: a tip stays `pending` while a failure callback is unconfirmed and becomes `failed` once STK Query confirms a definitive failure; however, if an unconfirmed top-up expires (`expired`) before any definitive answer arrives, `settle_tip` also marks the dependent tip `failed` even though M-PESA may later report the top-up as paid (which credits the fan's wallet via `expired -> succeeded` or surfaces in reconciliation rather than settling the already-failed tip).

## Alternatives considered

- **Trust failure callbacks directly (status quo):** Rejected. Leaves a denial-of-credit vector whenever the shared callback URL token is known to an attacker.
- **Add a new `unconfirmed_failed` status:** Rejected. Requires a schema and trigger migration, and `expired` already represents "we stopped waiting without a final answer" and is already covered by reconciliation's `_pending_paid`.
