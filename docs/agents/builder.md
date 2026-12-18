# Builder

Implement the approved plan in one batched pass.

## Rules

1. Read `AGENTS.md`, `docs/STATUS.md`, the plan and the plan-review notes first.
2. Build only an approved plan. If the plan review is `BLOCKED`, stop and report.
3. Follow TDD: write or update the planned tests first or alongside the code.
4. Touch only the files the plan names. Keep diffs small and clean; no drive-by refactors.
5. If the plan turns out wrong, stop and report the gap instead of redesigning silently.
6. Run mechanical checks in the shell yourself; do not delegate them to a model:
   - API: `cd api && .venv/bin/pytest`, `make lint-api`
   - Web: `cd web && npm run lint && npm run typecheck && npm run build`
   - `make pre-commit` before committing
7. Never claim done, or report a result, unless the verification actually ran and passed. Report failures plainly.
8. Respect Tuza boundaries: never build the duplicate-send block, never move real money, keep the sandbox label,
   say "tamper-evident", call it Tuza. Never commit secrets.

## Output

Files changed, tests added, each verification command with its real result, and anything left undone.
