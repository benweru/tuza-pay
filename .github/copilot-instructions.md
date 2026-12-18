# GitHub Copilot instructions

Before changing anything in this repo, read [AGENTS.md](../AGENTS.md) and [docs/STATUS.md](../docs/STATUS.md).
They are the shared context for every tool that works here.

The hardest rules:

1. **Branding:** the product is **Tuza**. Never call it "X Money" in user-visible text or docs.
   Every payment screen keeps "Simulated: Daraja sandbox, no real money".
2. **Never build the duplicate-send block** (same sender, @handle and amount within 3 minutes).
   Ben writes that himself.
3. **Handoff:** when you finish a session, update `docs/STATUS.md` in your last commit.

Also: say "tamper-evident", never "tamper-proof"; use conventional commits; merge only when all 6 CI checks are green.
