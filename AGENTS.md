# AGENTS.md

Shared instructions for every coding agent and tool on this repo: GitHub Copilot / Copilot CLI,
Grok Build, Cursor, Claude Code, Gemini CLI and others. The git repo is the shared context.
`.cursor/rules/` stays in the repo and still applies to Cursor.

## Session handoff

- **Start:** read this file, then [docs/STATUS.md](docs/STATUS.md), then `git log -n 5`.
- **Finish:** update `docs/STATUS.md` (what shipped, what is in progress, next up, new gotchas)
  in your last commit, so the next tool or person picks up where you stopped.

## What this project is

- **Name: Tuza** (Swahili for "reward"). Never call it "X Money" in user-visible text, docs or commit messages.
  The Python package is still `api/src/xmoney/` for historical reasons; leave it unless asked.
- Tuza is a creator-tipping social payments prototype for Kenya. It answers the panel question:
  *"How would a social platform implement direct pay-to-pay with in-platform wallets in Kenya
  without its own Central Bank licence?"*
- It **integrates** Safaricom's M-PESA through the Daraja API. It does not invent payment rails.
  A licensed partner would hold customer funds; the platform runs the ledger, handles and social layer.
- **Not a licensed payment service. Never move real money.** Only the Daraja sandbox or the local
  Daraja mock are used.
- Every payment screen keeps the label **"Simulated: Daraja sandbox, no real money"**.

## Wording and honesty

- Say **"tamper-evident"**, never "tamper-proof".
- The staff audit log is **tamper-evident** (Postgres triggers on `staff_audit_events`; [ADR 025](docs/adr/025-append-only-staff-audit-log.md)). Still not tamper-proof: superusers can bypass triggers.
- Never claim a result (test, benchmark, cost) that was not actually run.
- Ben owns this project and must defend it to a panel. Keep ADRs and README honest about limits.

## Hard boundary

- **Never build the duplicate-send block** (same sender, same @handle, same amount within 3 minutes).
  Ben writes and defends that himself. Do not add it, even as a "small extra".

## Repo layout

| Path | What it holds |
| --- | --- |
| `api/` | FastAPI + SQLAlchemy + Alembic backend (`api/src/xmoney/`, tests in `api/tests/`) |
| `web/` | Next.js frontend, Playwright e2e in `web/e2e/` |
| `docs/adr/` | Architecture decision records; new ones copy `template.md` and take the next number |
| `docs/critique/` | Critiques of designs and trade-offs |
| `docs/evidence/` | Test, chaos and "broke it on purpose" evidence |
| `docs/runbooks/` | Operational runbooks (Daraja sandbox, free demo deploy, console, ...) |
| `infra/` | Terraform for the AWS stack (kept as evidence; not woken unless asked) |
| `docs/STATUS.md` | Living handoff note |

## Verify locally

```bash
make setup                 # api/.venv, web/node_modules, pre-commit hooks
make lint                  # lint-api + lint-web
make test                  # test-api (pytest) + test-web
cd api && .venv/bin/pytest # backend tests
cd web && npm run lint && npm run typecheck && npm run build
cd web && npm run e2e      # Playwright (needs the compose demo stack)
make pre-commit
```

## Git and CI

- Conventional commits (`feat:`, `fix:`, `docs:`, `chore:`, `test:`), imperative and specific.
- Work on a feature branch, open a small PR, and merge only when **all 6 CI checks are green**:
  `api`, `web`, `compose`, `e2e`, `terraform`, `security`.
- Branch names: kebab-case, no milestone numbers (see [CONTRIBUTING.md](CONTRIBUTING.md)).
- Every commit is authored as Ben's GitHub identity `benweru`.
- Secrets never go in chat, commits, logs or docs.

## Agent roles & workflows

- **Playbooks (source of truth):** `docs/agents/planner.md`, `plan-reviewer.md`, `builder.md`, `code-reviewer.md`. Edit roles only here.
- **Shims:** `.grok/agents/` (Grok Build CLI), `.cursor/agents/` (Grok Build desktop), `.github/agents/*.agent.md` (GitHub Copilot).
  Models: plan `claude-opus-5-6-medium`, plan review `grok-4.7-medium-fast`, build `gemini-4-neon-medium` (`composer-2.5` for routine parts), code review `gpt-6.2-sol-medium`.
- **Grok Build CLI:** `/tuza-feature <task>` (`.grok/workflows/tuza-feature.js`) runs the four stages; it stops if the plan review is not approved.
- **Handoff:** `/handoff` (`.cursor/commands/handoff.md`, `.github/prompts/handoff.prompt.md`) updates `docs/STATUS.md`.
