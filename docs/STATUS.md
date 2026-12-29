# STATUS

Living handoff note. Read it at the start of a session; update it at the end. Keep it short.

**Last updated:** 2026-12-29

## Shipped recently

- **Social backend (PR in progress)** – posts, likes, comments, follows, profiles, reports, and public confirmed tip messages (migration `0022_social`, ADR 028). The current feed page still works. The new mobile and desktop UI is the next PR. Photo uploads are the PR after that.

- **Full reconciliation on the free demo** – the mock's STK payments survive restarts (`daraja_mock_payments`, migration `0021`), recon runs before the nightly reset, and the console lists 30 days of past checks (ADR 027).
- **Tuza branding and feed first** – replaced the leftover "X Money Kenya" logo, app icons and install name; the welcome page leads with creator tipping, and sign-in opens `/feed/`. The full redesign is still item 2 below.
- **`/tuza-feature` models** – planner `claude-opus-5-6-medium`, code review `gpt-6.2-sol-medium`. Plan review stays `grok-4.7-medium-fast`; build stays `gemini-4-neon-medium`.
- **Real Daraja sandbox switch** – test isolation from `api/.env` and exported rail vars, blank and padded-placeholder credential checks when `sandbox` is offered, `HANDLE` support on `make smoke-topup`, and updated Daraja sandbox runbooks (mock stays default and first when both rails are offered). Live KES 1 STK succeeded on 2026-12-22 (receipt `ULMP26LMBN`). An empty phone allowlist lets a public demo prompt any Safaricom number; a non-empty list still restricts it. STK account reference is `TuzaPay`. Sandbox B2C still uses placeholder credentials.
- **Automatic creator payout** – per-creator manual/instant/batch via B2C cash-out (migration `0020_tip_payouts`, `tip.payout` outbox job, `xmoney-tip-payouts sweep`, payout settings API, `/earnings` UI and ADR 026). Local verify: `pytest tests/test_tip_payouts.py`.
- **Append-only staff audit log** – Postgres `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers on `staff_audit_events` (migration `0019_staff_audit_append_only`), pytest coverage, and ADR 025.
- **Shared agent context** – `AGENTS.md`, `.github/copilot-instructions.md` and `docs/STATUS.md` (PR #45).
- **Shared agent roles** – playbooks in `docs/agents/`, shims for Grok Build CLI, Grok Build desktop and Copilot, `/tuza-feature` workflow, `/handoff` commands and PR template (PR #46).
- **PR #41** – Tuza rebrand and README repositioned around the social payments panel question.
- **PR #42** – Creator tip feed: mock feed `/feed`, tip sheet (wallet or M-PESA STK), creator `/earnings`, ADR 023.
- **PR #43** – Next.js upgraded to 16.4.6 for security advisories.
- **PR #44** – STK Query confirmation before failing a top-up (ADR 024). A failure callback no longer fails a top-up until STK Query returns a definitive failure.

## Next up (priority order)

1. **Social redesign** – backend is on `feature/social-backend` and not merged. Next: separate mobile and desktop UI, then posting with photo uploads. Figma: [Tuza redesign](https://www.figma.com/design/EOcrQZKTgli6cnHJuqJTOU).
2. **Free deploy** – live at <https://tuza-pay.onrender.com> (Neon Free Postgres, Render Free API, Render static site; no Cloudflare). Timed jobs run from GitHub Actions (`free-demo-jobs.yml`). The `FREE_DEMO_DATABASE_URL` repository secret is set. Runbook: `docs/runbooks/free-demo-deploy.md`.
3. **Duplicate-send block** – **Ben only. Do not build.**

## Known gaps and notes

- The mock's STK payments and the ledger share one database, so recon on the demo cannot catch a problem that damages both (ADR 027). The unused AWS schedules still run recon after the reset.
- Staff audit log: tamper-evident via Postgres triggers (migration `0019`); still not tamper-proof (no hash chain or external WORM shipping, and database superusers/owners can bypass triggers).
- Automatic creator payout has no wallet reservation between tip credit and B2C hold; see ADR 026 and ADR 023 gaps.
- ADR 023 gaps: no wallet reservation between M-PESA top-up credit and tip settlement; fee re-quoted at settlement;
  whole-shilling tips only.
- The licensed-partner boundary, KYC limits and tip dispute states are paper designs, not code.
- No KYC tiers, limits or AML rules yet.
- Ben paused scheduled dates; work continues until he judges it good enough. Builds were paused on 2026-12-18.
