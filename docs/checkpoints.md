# Checkpoints

Agents keep building between these. Catch Ben up only here: what landed, what is next, and the questions. Do not wake AWS unless a checkpoint decision needs it.

1. **M3 ops console on main** — answered 21 Oct 2026.
   - Demo staff PIN: keep published `@ops` / `2580`.
   - Apply / refund / reverse: HTTP now, staff session only. Remember: an open public demo must not leave this minting surface on (`CONSOLE_MONEY_MOVING_ENABLED`, ADR 019).
2. **Portfolio polish ready (before waking AWS)** — reframed 1 Dec 2026 as a finished portfolio project (M4–M6 moved to "What I'd do next").
   - README rewrite: one-line pitch, M-PESA explainer, one architecture diagram, 3 hardest problems (Problem → Decision → Proof), honest numbers (local k6 + test counts + cost estimates), drop unbacked mutation-score claims.
   - Self-serve demo: one-click "Try demo as @amina" login (`POST /v1/auth/demo-sign-in`) so reviewers can top up, send, and inspect the ledger without registering.
   - **Questions at this checkpoint:**
     - Ready to wake AWS (`make aws-up` + `demo-reset`) for the live demo link and actual Cost Explorer figure?
     - Ready to record the 60–90s demo video and paste its link into the README?
     - Rename the repo now or ship as `xmoney-kenya`?
