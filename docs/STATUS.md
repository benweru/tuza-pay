# STATUS

Living handoff note. Read it at the start of a session; update it at the end. Keep it short.

**Last updated:** 2026-12-18

## Shipped recently

- **Append-only staff audit log** – Postgres `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers on `staff_audit_events` (migration `0019_staff_audit_append_only`), pytest coverage, and ADR 025.
- **Shared agent context** – `AGENTS.md`, `.github/copilot-instructions.md` and `docs/STATUS.md` (PR #45).
- **Shared agent roles** – playbooks in `docs/agents/`, shims for Grok Build CLI, Grok Build desktop and Copilot, `/tuza-feature` workflow, `/handoff` commands and PR template (PR #46).
- **PR #41** – Tuza rebrand and README repositioned around the social payments panel question.
- **PR #42** – Creator tip feed: mock feed `/feed`, tip sheet (wallet or M-PESA STK), creator `/earnings`, ADR 023.
- **PR #43** – Next.js upgraded to 16.4.6 for security advisories.
- **PR #44** – STK Query confirmation before failing a top-up (ADR 024). A failure callback no longer fails a top-up until STK Query returns a definitive failure.

## Next up (priority order)

1. **Automatic creator payout per settled tip** – per-creator setting: instant or batch, via the existing B2C cash-out path,
   idempotent. Fix truncated post IDs on `/earnings`. Add an ADR and update the known gaps in ADR 023.
2. **Real Daraja sandbox switch** – Ben's sandbox consumer key and secret are saved and the OAuth check returned 200.
   Keep the mock rail as the default for CI and local runs.
3. **Free deploy** – Neon Free Postgres + Render Free API + Cloudflare Pages web + a scheduled GitHub Actions job for
   timed tasks (STK status check, nightly demo reset, reconciliation). Update `docs/runbooks/free-demo-deploy.md`.
4. **Minimal X-style UI redesign** – Design Creek's spec, tokens and mockups are in
   [Figma](https://www.figma.com/design/EOcrQZKTgli6cnHJuqJTOU); the files are on the shared box under
   `/workspace/design/tuza-redesign/` (`DESIGN.md`, `tokens.css`, `tailwind-theme.css`, `png/`). Ben approved it with later tweaks.
5. **Duplicate-send block** – **Ben only. Do not build.**

## Known gaps and notes

- Staff audit log: tamper-evident via Postgres triggers (migration `0019`); still not tamper-proof (no hash chain or external WORM shipping, and database superusers/owners can bypass triggers).
- Creator payout today is a manual "Pay out to M-PESA" link from `/earnings` to the B2C cash-out.
- ADR 023 gaps: no wallet reservation between M-PESA top-up credit and tip settlement; fee re-quoted at settlement;
  whole-shilling tips only.
- The licensed-partner boundary, KYC limits and tip dispute states are paper designs, not code.
- No KYC tiers, limits or AML rules yet.
- Ben paused scheduled dates; work continues until he judges it good enough. Builds were paused on 2026-12-18.
