import { cx } from "./ui";

export function SimulatedLabel({ className }: { className?: string }) {
  return (
    <p
      role="note"
      data-testid="simulated-label"
      className={cx(
        "rounded-full border border-warn/25 bg-warn-soft px-3 py-1 text-center text-xs font-medium text-warn",
        className,
      )}
    >
      Simulated: Daraja sandbox, no real money
    </p>
  );
}
