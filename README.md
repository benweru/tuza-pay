# Tuza

*Tuza* is Swahili for "reward".

> **"How would a social platform implement direct pay-to-pay with in-platform wallets in Kenya without its own Central Bank licence?"**

**Live demo:** <https://tuza-pay.onrender.com>. Simulated money only. It runs on free hosting, so the first visit can take about a minute to wake up.

Tuza is a working answer to that panel question, built around one user story: **creator tipping**. A fan opens a creator's post on a social platform, taps **Tip**, and pays the creator's `@handle` straight from M-PESA, while a **licensed partner** holds the customer funds. The platform runs the ledger, the handles and the social layer. It integrates Safaricom's **M-PESA** through the Daraja API rather than inventing new payment rails.

[![CI](https://github.com/benweru/tuza-pay/actions/workflows/ci.yml/badge.svg)](https://github.com/benweru/tuza-pay/actions/workflows/ci.yml)
[![Evidence](https://img.shields.io/badge/evidence-index-0a5)](docs/evidence/README.md)
[![ADRs](https://img.shields.io/badge/decisions-25%20ADRs-0a5)](docs/adr/README.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> **Not a licensed payment service. No real money moves.**
> Everything runs on the Safaricom **Daraja sandbox** (shortcode `174379`) or a local Daraja mock, and all money in it is simulated. The API refuses to start outside sandbox mode, and the Daraja client refuses every Safaricom host except `sandbox.safaricom.co.ke`. Not affiliated with Safaricom.

---

## The answer

Under the **National Payment System Act, s.12**, providing payment services in Kenya requires authorisation from the Central Bank of Kenya (CBK). A social platform does not need to become a licensed payment provider itself. Instead:

1. **A licensed partner holds the money.** Customer funds sit in a trust account held by a CBK-authorised partner (for example a bank or a licensed payment service provider) that also connects to M-PESA.
2. **The platform runs the books and the product.** It keeps a balanced double-entry ledger per `@handle`, moves value between handles, and drives M-PESA money-in (STK Push) and money-out (B2C) through the partner.
3. **The two records are reconciled.** Every day the platform compares its ledger with what the rail and the partner's settlement records say, and flags any disagreement instead of silently fixing it.

The hard engineering problem is keeping those records in agreement when M-PESA messages arrive twice, late, or never. That is what this codebase is built to prove.

### Architecture

```mermaid
flowchart LR
  subgraph platform["Social platform (not licensed)"]
    social["Social feed + tip button<br/>(built)"] --> web["Next.js app + staff console"]
    web --> api["FastAPI API"]
    api --> db[("Postgres 16<br/>double-entry ledger + outbox<br/>handles")]
    worker["Outbox worker"] --> db
    recon["Daily reconciler"] --> db
  end
  subgraph partner["Licensed partner (CBK-authorised)"]
    trust["Trust account holding customer funds<br/>(design on paper)"]
  end
  worker -->|"STK Push / B2C payout"| rail["M-PESA via Daraja sandbox<br/>(mock or sandbox.safaricom.co.ke)"]
  rail -->|"callbacks"| api
  api -->|"STK Query confirms before credit"| rail
  recon -->|"Transaction Status + settlement"| rail
  rail -.-> trust
```

Solid lines are built. The licensed-partner boundary is a design on paper (see [roadmap](#roadmap-by-dec-31)).

---

## What's built

| Area | What it does | Where |
| --- | --- | --- |
| **M-PESA top-ups** | STK Push to the user's phone. A success callback only records that a callback arrived; the wallet is credited **only after an STK Query confirms** the payment on the rail, so duplicate or forged callbacks cannot mint money. A failure callback is treated the same way: the top-up is marked failed **only after STK Query returns a definitive failure code**, so a forged failure cannot deny credit to a customer who paid. A top-up with no callback is queried by the stale resolver before anything is decided. | [ADR 005](docs/adr/005-stk-topup-state-machine.md), [ADR 009](docs/adr/009-stk-query-before-credit.md), [ADR 024](docs/adr/024-confirm-failure-with-stk-query.md), [critique](docs/critique/m2-stk-query-confirm.md) |
| **Handle-to-handle transfers** | Send to an `@handle` with a fee quote. Both wallets are locked in id order before the balance check, so concurrent sends cannot overdraw. | [ADR 010](docs/adr/010-wallet-running-balance-no-float-lock.md), [ADR 014](docs/adr/014-p2p-fee-engine.md) |
| **B2C cash-out** | A user withdraws to their own M-PESA number. Funds are held first, then settled or released from the B2C result; a timeout keeps the hold rather than refunding early. | [ADR 013](docs/adr/013-b2c-cashout.md) |
| **Creator tip feed** | A mock social feed (`/feed`) of seeded creator posts. A fan taps **Tip**, picks KES 50, 100, 200 or a custom amount, and pays from their wallet balance or straight from M-PESA with an STK Push that is confirmed by an STK Query. The tip is saved before any money moves, then posts to the ledger **once** as an ordinary handle-to-handle transfer from the fan to the creator, using the existing transfer code and idempotency keys derived from the tip. The fan sees pending, confirmed or failed. The creator's earnings page (`/earnings`) refreshes every 5 seconds and offers **Pay out to M-PESA**, which opens the existing B2C cash-out. Every payment screen is labelled "Simulated: Daraja sandbox, no real money". Runs on the local Daraja mock or the Daraja sandbox; all money is simulated. | [ADR 023](docs/adr/023-creator-tips.md), `api/src/xmoney/tips/`, `web/app/feed/` |
| **Balanced ledger** | Double-entry journal in integer KES cents (never floats). Postgres triggers refuse unbalanced entries and block `UPDATE`, `DELETE` and `TRUNCATE` on posted lines, making the ledger **tamper-evident**. | [ADR 002](docs/adr/002-ledger-design.md) |
| **Idempotency** | Client idempotency keys are bound to a hash of the request, so reusing a key with different details is rejected instead of replayed. Ledger postings carry their own keys (for example `topup:{id}`). | `api/src/xmoney/transfers/service.py` |
| **Reliable rail calls** | STK Push and B2C requests go through a transactional outbox with retries and a dead-letter queue. | [ADR 011](docs/adr/011-transactional-outbox.md), [ADR 012](docs/adr/012-stk-push-via-outbox.md) |
| **Reconciliation, suspense, reversals** | The reconciler classifies breaks between ledger, callbacks, status queries and a mock settlement file without moving money. Unmatched cash is parked in suspense and applied or refunded by staff. Corrections are new contra entries; large reversals need a second, different staff approver. | [ADR 015](docs/adr/015-reconciliation.md)–[ADR 017](docs/adr/017-reversals.md), [ADR 020](docs/adr/020-recon-suspense-glue.md), [ADR 021](docs/adr/021-mock-settlement-file.md) |
| **Auth** | Phone, PIN and a one-time code. PINs are hashed with **Argon2id**, with lockout after repeated failures. Staff have separate console sessions. | [ADR 004](docs/adr/004-pin-otp-sign-in.md), [ADR 018](docs/adr/018-staff-console.md) |
| **Staff console** | User lookup, ledger explorer, recon breaks, suspense, reversals, DLQ and a tamper-evident audit log of staff actions (append-only triggers on `staff_audit_events`). | [ADR 018](docs/adr/018-staff-console.md), [ADR 025](docs/adr/025-append-only-staff-audit-log.md) |

<p>
  <img src="docs/images/wallet-home.png" alt="Home: balance and recent activity" width="200" />
  <img src="docs/images/wallet-top-up.png" alt="Top-up waiting for M-PESA" width="200" />
  <img src="docs/images/wallet-send.png" alt="Confirming a send to @baraka" width="200" />
  <img src="docs/images/wallet-history.png" alt="Transaction history" width="200" />
</p>

<p>
  <img src="docs/images/feed-tip.png" alt="Creator feed with a Tip button on each post" width="200" />
  <img src="docs/images/tip-confirmed.png" alt="A tip confirmed after the M-PESA prompt" width="200" />
  <img src="docs/images/creator-earnings.png" alt="Creator earnings with a payout link to cash-out" width="200" />
</p>

---

## How correctness is proven

| Evidence | Result | Where |
| --- | --- | --- |
| Automated tests | **343 pytest tests** pass, including property-based ledger tests (200 examples each) and a 1,000-fault chaos suite, plus Playwright end-to-end tests | `api/tests/`, `web/e2e/` |
| Coverage | **88.4%** API line coverage; CI enforces at least 80% | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| CI | **6 jobs** on every PR: `api`, `web`, `compose`, `e2e`, `terraform`, `security` | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| "Broke it on purpose" checks | Guards were deleted one at a time and the suite confirmed to fail, then reverted. For example, removing the top-up row lock makes `test_concurrent_duplicate_callbacks_apply_once` fail, and skipping the sender lock makes `test_100_concurrent_sends_never_overdraw` fail. | [`docs/evidence/correctness.md`](docs/evidence/correctness.md) |
| Chaos suite | 1,000 injected faults (duplicate, dropped and delayed callbacks, unmatched receipts) plus a killed worker: **0 unexplained differences, 0 ledger drift** | [`docs/evidence/chaos.md`](docs/evidence/chaos.md) |
| Load test (local Docker Compose, 8 VUs) | 5,006 sends at **24.3 sends/s**, p50 207 ms, p95 395 ms, p99 497 ms, **0.00% server errors**, ledger drift 0 | [`docs/evidence/load-tests.md`](docs/evidence/load-tests.md) |
| Decision records | 25 ADRs explain each design choice and the alternatives rejected | [`docs/adr/`](docs/adr/README.md) |
| Critiques | Written reviews of each slice, including its weakest points | [`docs/critique/`](docs/critique/README.md) |

No automated mutation-testing score is claimed; the "broke it on purpose" checks above are the deliberate-fault evidence.

---

## Run it locally

```bash
make demo
```

- **App:** <http://localhost:3000>. Click **Try demo as @amina** for a seeded account, or register your own handle. Uses the mock M-PESA rail by default; the real Daraja sandbox also works (see [`docs/runbooks/daraja-sandbox-top-up.md`](docs/runbooks/daraja-sandbox-top-up.md)).
- **Staff console:** <http://localhost:3000/console/sign-in/> (staff handle `ops`, PIN `2580`; sandbox demo credentials).
- **API docs:** <http://127.0.0.1:8000/docs>. Every response carries `X-Sandbox: true` and `X-Moves-Real-Money: false`.
- **Tests:** `make test`.
- **More:** [runbooks](docs/runbooks/) · [developer reference](docs/developer-reference.md) · [contributing](CONTRIBUTING.md).

**Stack:** FastAPI · PostgreSQL 16 · SQLAlchemy 2 + Alembic · Next.js (App Router, TypeScript, Tailwind, TanStack Query) · Playwright · k6 · Terraform.

---

## Honest limits

- **Sandbox only.** No production M-PESA agreement, no licensed partner integration, and no real funds.
- **The licensed-partner boundary is a design, not code.** The trust-account and settlement arrangement is being written up on paper.
- **The staff audit log is tamper-evident, not tamper-proof.** Postgres triggers block `UPDATE`, `DELETE`, and unprivileged `TRUNCATE` on `staff_audit_events`; a database superuser can still bypass them. There is no hash chain or external WORM archive.
- **No duplicate-send warning.** A user who taps send twice with different idempotency keys can pay twice.
- **No KYC tiers, transaction limits or AML rules yet.**
- **Load numbers are a local baseline**, not a production capacity claim.

---

## Roadmap (by Dec 31)

**In progress (by Dec 31):**

- [x] A mock social feed UI showing the creator-tipping journey live: a fan opens a creator's post, taps **Tip**, and pays from their wallet or gets an STK Push prompt, the tip lands in the ledger, and the creator's earnings update. Creator payout reuses the existing B2C cash-out (a link from the earnings page, not an automatic payout per tip). Every payment screen is labelled **simulated**. ([ADR 023](docs/adr/023-creator-tips.md))
- Design on paper: the licensed-partner boundary and settlement, KYC limits with a threat model, and payment states and dispute handling for a missing tip.
- [x] An append-only staff audit log, enforced by a database trigger and covered by a test that tries to edit it ([ADR 025](docs/adr/025-append-only-staff-audit-log.md)).
- Confirming failed payments with a status query before marking them failed.
- A duplicate-send block for the same sender, recipient and amount within a short window.

**Later:** KYC tiers and limits mapped to the National Payment System Regulations, risk rules and an AML case queue, TOTP and callback IP allowlisting for the console, and tracing.
