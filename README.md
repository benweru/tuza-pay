# X Money for Kenya

**A pay-by-`@handle` wallet whose books stay correct when payment messages arrive twice, late, or never.**

[![CI](https://github.com/benweru/xmoney-kenya/actions/workflows/ci.yml/badge.svg)](https://github.com/benweru/xmoney-kenya/actions/workflows/ci.yml)
[![Evidence](https://img.shields.io/badge/evidence-index-0a5)](docs/evidence/README.md)
[![ADRs](https://img.shields.io/badge/decisions-22%20ADRs-0a5)](docs/adr/README.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> **Sandbox only · not a payment service · not affiliated with X Corp or Safaricom.**  
> No Central Bank of Kenya licence. **Cannot move real money.** The API refuses to start outside sandbox mode, and the Daraja client refuses every Safaricom host except `sandbox.safaricom.co.ke`.

- **Try it locally:** `make demo` → wallet on <http://localhost:3000> (uses the mock M-PESA rail by default; the real Safaricom Daraja sandbox rail also works — see [`docs/runbooks/daraja-sandbox-top-up.md`](docs/runbooks/daraja-sandbox-top-up.md)).
- **Live demo ($0/month):** hosted on **Cloudflare Pages + Render Free + Neon Postgres** (link added once connected; see [`docs/runbooks/free-demo-deploy.md`](docs/runbooks/free-demo-deploy.md)). Full AWS Terraform (`infra/terraform/`) is kept in the repo as IaC evidence, but the live demo uses the $0 stack to avoid AWS's ~$40–57/month awake (or ~$4–6/month idle) baseline.
- **Walkthrough video (60–90s):** *coming next once the live demo is awake.*

<p>
  <img src="docs/images/wallet-home.png" alt="Home: balance and recent activity" width="200" />
  <img src="docs/images/wallet-top-up.png" alt="Top-up waiting for M-PESA" width="200" />
  <img src="docs/images/wallet-send.png" alt="Confirming a send to @baraka" width="200" />
  <img src="docs/images/wallet-history.png" alt="Transaction history" width="200" />
</p>

---

## Context for international readers: what is M-PESA?

In Kenya, **M-PESA** (run by Safaricom) is the default everyday payment rail — most people pay from a mobile-money balance tied to their phone number, not a credit card. To fund a wallet, the app calls Safaricom's **Daraja** API to trigger an **STK Push** (a PIN prompt pushed straight to the user's phone). Confirmation arrives later as an asynchronous HTTP **callback** — which, on a real mobile network, can arrive twice, arrive late, or never arrive at all.

---

## Architecture

```mermaid
flowchart LR
  web["Next.js PWA + /console"] --> api[FastAPI API]
  api --> db[(Postgres 16: double-entry ledger + outbox)]
  worker[Outbox worker] --> db
  worker --> rail[PaymentsProvider: Mock or Daraja Sandbox]
  rail -->|STK / B2C callbacks| api
  api -->|STK Query confirm| rail
  recon[Daily reconciler] --> db
  recon -->|Transaction Status + settlement| rail
```

One database, one API, one outbox worker, and a scheduled reconciler. Money is stored as integer Kenya-shilling cents (1 KES = 100 cents), never floats. Postgres triggers refuse unbalanced journal entries and block any `UPDATE` or `DELETE` on posted lines.

---

## The three hardest problems

### 1. Duplicate, late, or forged callbacks that never double-credit
- **Problem:** Mobile-money webhooks are at-least-once and arrive out of order. A duplicate callback can credit a wallet twice; a forged callback hitting a leaked URL can mint money out of thin air; a dropped callback leaves a paid user with a KES 0 balance.
- **Decision:** Every top-up moves through a database-enforced state machine (`initiated → pending → succeeded | failed | expired`) with `SELECT … FOR UPDATE` row locking and a ledger idempotency key (`topup:{id}`). A success callback only marks the top-up "callback received" — the wallet is credited **only after an STK Query confirms** the payment on the rail. Dropped callbacks are recovered by the same query ([ADR 005](docs/adr/005-stk-topup-state-machine.md), [ADR 009](docs/adr/009-stk-query-before-credit.md)).
- **Proof:** `api/tests/test_topups.py` (`test_concurrent_duplicate_callbacks_apply_once` fires 10 concurrent callbacks and credits once; `test_a_forged_success_callback_with_the_correct_token_credits_nothing` credits nothing; `test_a_dropped_callback_is_recovered_with_stk_query` recovers a lost webhook). In [`docs/evidence/chaos.md`](docs/evidence/chaos.md), 1,000 injected faults end with **0 unexplained differences** and **0 ledger drift**.

### 2. Reconciliation that reports mismatches without silently fixing them
- **Problem:** Even with idempotent webhooks, external rails and internal books eventually disagree (for example, M-PESA settles a payment whose callback never reached us). Auto-crediting wallets from a nightly script is dangerous — a buggy file or parser would silently mint money.
- **Decision:** The reconciler (`xmoney-recon`) compares our ledger, callback log, STK Query, and a mock settlement file, and **only classifies** breaks (`missing_on_ledger`, `missing_on_rail`, `amount_mismatch`, `running_balance_drift`, `trial_unbalanced`, `in_flight_hold`) without moving money. Operators park unmatched cash in `system:suspense`, then apply it to a wallet or refund it with a new compensating entry — which quiets the break on the next run ([ADR 015](docs/adr/015-reconciliation.md), [ADR 016](docs/adr/016-suspense.md), [ADR 020](docs/adr/020-recon-suspense-glue.md), [ADR 021](docs/adr/021-mock-settlement-file.md)).
- **Proof:** `api/tests/test_recon.py` (orphan settlement rows, running-balance drift, wrong-amount callbacks, quiet-on-close) and `api/tests/test_suspense.py`, viewable in the staff console at `/console/recon/` and `/console/suspense/`.

### 3. Reversals that need a second approval (maker-checker)
- **Problem:** Editing or deleting a posted ledger row destroys the audit trail. At the same time, letting a single operator reverse a large payment without oversight creates an internal fraud hole — and reversing after the recipient already spent the money would overdraw their wallet.
- **Decision:** Postings are sealed append-only by Postgres triggers; every reversal posts a brand-new contra journal entry (`reverse:{id}`). Reversals at or above KES 100 (`REVERSAL_MAKER_CHECKER_CENTS`) stay `proposed` until a **different** staff actor approves them. If the recipient has already spent the funds, the reversal refuses rather than overdrawing. On a public HTTPS deployment, money-moving console routes refuse to start ([ADR 017](docs/adr/017-reversals.md), [ADR 018](docs/adr/018-staff-console.md), [ADR 019](docs/adr/019-console-money-moving.md)).
- **Proof:** `api/tests/test_reversals.py` (`test_a_large_reversal_needs_a_different_checker`, `test_reversal_refuses_to_overdraw_the_recipient`) and `api/tests/test_console.py` (staff session isolation, two-staff maker-checker over HTTP, 404 when disabled).

---

## Honest numbers

Every number below comes from a command in this repo. Nothing is extrapolated.

| Metric | Measured | Where |
| --- | --- | --- |
| Automated tests | **241 pytest tests** (including 3 Hypothesis property tests × 200 examples + 1,000-fault chaos suite) + **4 Playwright e2e tests** | `api/tests/`, `web/e2e/` |
| API line coverage | **≥ 80% enforced** in CI (`pytest --cov-fail-under=80`) | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| Chaos suite | **1,000 injected faults** (900 duplicate callbacks, 40 dropped, 40 delayed outbox, 20 unmatched) + compose worker `docker kill` → **0 unexplained, 0 drift** | [`docs/evidence/chaos.md`](docs/evidence/chaos.md) |
| Local load test (Docker Compose, 8 VUs, 80% sends / 20% top-ups) | **24.3 sends/s** (`5,006` sends), **p50 207 ms**, **p95 395 ms**, **p99 497 ms**, **0.00% 5xx** | [`docs/evidence/load-tests.md`](docs/evidence/load-tests.md) |
| Hosting cost | **$0/month** live portfolio demo (Cloudflare Pages + Render Free + Neon; ~30–50s cold start after 15 min idle). AWS Terraform in `infra/terraform/` is kept as IaC reference (~$40–57/month awake, ~$4–6/month idle on Lambda + stopped RDS) | [`docs/runbooks/free-demo-deploy.md`](docs/runbooks/free-demo-deploy.md), [`docs/runbooks/aws-costs.md`](docs/runbooks/aws-costs.md) |

---

## Run it locally

```bash
make demo
```

- **Wallet PWA:** <http://localhost:3000> — click **Try demo as @amina** for an instant seeded wallet with balance and history (no sign-up needed), or register your own handle. Uses the mock M-PESA rail by default; the real Daraja sandbox rail also works.
- **Operations console:** <http://localhost:3000/console/sign-in/> — staff handle `ops`, PIN `2580` (separate session from wallet users).
- **API docs:** <http://127.0.0.1:8000/docs> (`X-Sandbox: true` and `X-Moves-Real-Money: false` on every response).
- **Deeper notes:** [22 ADRs](docs/adr/README.md) · [product positioning](docs/positioning.md) · [runbooks](docs/runbooks/) · [developer reference](docs/developer-reference.md) · [contributing](CONTRIBUTING.md).

---

## Stack

FastAPI · PostgreSQL 16 · SQLAlchemy 2 + Alembic · Next.js (App Router, static export, TypeScript, Tailwind, TanStack Query) · Playwright · k6 · Terraform on AWS (ECS Fargate, RDS, ALB, S3 + CloudFront, EventBridge Scheduler, GitHub OIDC).

---

## What I'd do next

To take this from a money-correctness prototype toward a real Kenyan e-wallet (still requiring Central Bank of Kenya / licensed PSP authorisation and a production Safaricom agreement):

1. **KYC tiers & transaction limits** — Tier 0/1/2 limits mapped to Kenya's National Payment System Regulations and mocked IPRS ID checks, plus Data Protection Act 2019 envelope encryption (KMS) and pseudonymise-not-delete for ledger retention.
2. **Risk rules & AML case queue** — velocity, structuring, and new-payee scoring feeding an ops case queue in `/console` with sanctions screening.
3. **Production hardening** — TOTP two-factor and explicit CSRF tokens for `/console`, Safaricom callback IP allowlisting, OpenTelemetry traces to X-Ray, and CloudWatch SLO alarms.
4. **Merchant payments** — API keys, HMAC-signed webhooks with retries, and Lipa QR checkout.
