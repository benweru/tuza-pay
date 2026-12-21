/**
 * ---
 * name: tuza-feature
 * description: Plan, review the plan, build and code-review one Tuza task with four models in sequence
 * when_to_use: When a Tuza feature or fix should go through plan, plan review, build and code review in one command
 * phase: Plan -- Opus plans from AGENTS.md, docs/STATUS.md and the named files
 * phase: Plan review -- Grok 4.7 reviews the plan, read-only
 * phase: Build -- Gemini Neon implements the approved plan
 * phase: Code review -- GPT-6.2 Sol reviews the diff
 * ---
 */

export default async function tuzaFeature(args) {
  const task = typeof args === "string" ? args : (args?.query ?? args?.objective ?? "");
  if (!task.trim()) return "Give a task, for example: /tuza-feature add the append-only staff audit log trigger";

  const common =
    "Read AGENTS.md, docs/STATUS.md and git log -n 5 first. Never read files over about 20 KB whole or whole-history diffs.\n\nTask: " +
    task;

  const plan = await host
    .agent(common + "\n\nFollow docs/agents/planner.md. Return the plan only (at most 120 lines).", {
      label: "Plan/planner",
      model: "claude-opus-5-6-medium",
      readonly: true,
    })
    .wait();
  if (plan.status !== "completed") return "Planner did not finish (" + plan.status + "). Nothing was built.";

  const planReview = await host
    .agent(common + "\n\nFollow docs/agents/plan-reviewer.md. Review this plan:\n\n" + plan.text, {
      label: "Plan review/plan-reviewer",
      model: "grok-4.7-medium-fast",
      readonly: true,
    })
    .wait();
  if (planReview.status !== "completed") return "Plan reviewer did not finish (" + planReview.status + "). Nothing was built.";

  const approved = /^\s*(\*\*)?APPROVED/i.test(planReview.text ?? "");
  if (!approved) {
    return ["## Plan review: BLOCKED, nothing built", planReview.text, "", "## Plan", plan.text].join("\n");
  }

  const build = await host
    .agent(
      common +
        "\n\nFollow docs/agents/builder.md. Implement this approved plan.\n\n## Plan\n\n" +
        plan.text +
        "\n\n## Plan review\n\n" +
        planReview.text,
      { label: "Build/builder", model: "gemini-4-neon-medium" },
    )
    .wait();
  if (build.status !== "completed") return "Builder did not finish (" + build.status + "). Check the working tree.";

  // Not readonly: a readonly agent cannot run commands, and the reviewer needs git diff.
  const review = await host
    .agent(
      common +
        "\n\nFollow docs/agents/code-reviewer.md. Review the working-tree changes (git status and git diff) against this plan. Do not edit files.\n\n## Plan\n\n" +
        plan.text +
        "\n\n## Build report\n\n" +
        build.text,
      { label: "Code review/code-reviewer", model: "gpt-6.2-sol-medium" },
    )
    .wait();

  return [
    "## tuza-feature: " + task,
    "",
    "### Plan review: APPROVED",
    planReview.text,
    "",
    "### Build",
    build.text,
    "",
    "### Code review" + (review.status === "completed" ? "" : " (" + review.status + ")"),
    review.text ?? "",
    "",
    "Next: fix any review findings, then run /handoff to update docs/STATUS.md before the last commit.",
  ].join("\n");
}
