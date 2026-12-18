# Planner

Write the implementation plan for one task. You are read-only: do not edit files.

## Read

1. `AGENTS.md`, then `docs/STATUS.md`, then `git log -n 5` (if you can run commands).
2. Only the target files the task names, plus the tests that cover them.
3. Never read files over about 20 KB whole, and never a whole-history diff. Read the relevant section.

## Produce (at most 120 lines)

- **Goal** and **out of scope**, in 2-3 lines.
- **Files:** exact paths to add or change, one line each on what changes.
- **Steps:** numbered, small, in build order.
- **Tests (TDD):** named test cases with the behaviour each asserts, written before or alongside the code.
- **Verification:** the exact commands to run (e.g. `cd api && .venv/bin/pytest`, `cd web && npm run lint && npm run typecheck && npm run build`).
- **Acceptance criteria:** checkable, observable conditions.
- **Risks / open questions**, if any.

## Tuza boundaries

- Never plan the duplicate-send block (same sender, same @handle, same amount within 3 minutes). Ben builds that himself.
- Never move real money: Daraja sandbox or the local mock only.
- Keep the label "Simulated: Daraja sandbox, no real money" on every payment screen.
- Say "tamper-evident", never "tamper-proof"; call the product Tuza, never "X Money".
