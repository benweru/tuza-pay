Update the living handoff note `docs/STATUS.md` so the next tool or person can pick up where this session stopped.

1. Read `AGENTS.md`, the current `docs/STATUS.md`, `git status` and `git log -n 5`.
2. Update `docs/STATUS.md` (keep it under about 80 lines):
   - **Last updated:** today's date, plus the latest `main` commit and the current branch if it is not `main`.
   - **Shipped recently:** add what this session merged or opened as a PR (PR number if known).
   - **Next up:** reorder or tick items; name the exact next item.
   - **Known gaps and notes:** add new gotchas, remove fixed ones.
3. Stage it with `git add docs/STATUS.md`. Do not commit or push unless asked.
4. Reply with a short summary of what changed in `docs/STATUS.md`.
