"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { SignedInShell } from "@/components/app-shell";
import { BackIcon, SparkIcon } from "@/components/icons";
import { SimulatedLabel } from "@/components/simulated-label";
import {
  Alert,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  Field,
  Input,
  PageTitle,
  Skeleton,
  cx,
} from "@/components/ui";
import {
  useBalance,
  useEarnings,
  usePayoutSettings,
  useUpdatePayoutSettings,
} from "@/lib/api/hooks";
import { formatKes, formatWhen } from "@/lib/format";

type PayoutMode = "manual" | "instant" | "batch";

const PAYOUT_CHIP: Record<string, { label: string; className: string }> = {
  queued: { label: "Payout queued", className: "bg-warn-soft text-warn border-warn/20" },
  initiated: { label: "Payout starting", className: "bg-warn-soft text-warn border-warn/20" },
  pending: { label: "Payout pending", className: "bg-warn-soft text-warn border-warn/20" },
  sent: { label: "Payout sent", className: "bg-warn-soft text-warn border-warn/20" },
  succeeded: {
    label: "Paid to M-PESA",
    className: "bg-brand-soft text-brand-strong border-brand/20",
  },
  failed: { label: "Payout failed", className: "bg-danger-soft text-danger border-danger/20" },
  expired: { label: "Payout expired", className: "bg-danger-soft text-danger border-danger/20" },
  cancelled: { label: "Payout cancelled", className: "bg-surface text-muted border-line" },
};

function PayoutStatusChip({ status }: { status: string }) {
  const style = PAYOUT_CHIP[status] ?? {
    label: `Payout: ${status}`,
    className: "bg-surface text-muted border-line",
  };
  return (
    <span
      data-testid="payout-status-chip"
      className={cx(
        "inline-flex w-fit items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold",
        style.className,
      )}
    >
      {style.label}
    </span>
  );
}

export default function EarningsPage() {
  return (
    <SignedInShell>
      <EarningsView />
    </SignedInShell>
  );
}

function PayoutSettingsCard() {
  const settings = usePayoutSettings();
  const update = useUpdatePayoutSettings();
  const [draftMode, setDraftMode] = useState<PayoutMode | null>(null);
  const [draftPhone, setDraftPhone] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);

  const mode: PayoutMode = draftMode ?? settings.data?.mode ?? "manual";
  const phone: string = draftPhone ?? settings.data?.phone_e164 ?? "";

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSavedNotice(false);
    update.mutate(
      { mode, phone: phone.trim() ? phone.trim() : null },
      {
        onSuccess: () => {
          setDraftMode(null);
          setDraftPhone(null);
          setSavedNotice(true);
        },
      },
    );
  }

  return (
    <Card className="flex flex-col gap-3">
      <div>
        <h2 className="text-base font-semibold text-ink">Automatic payouts</h2>
        <p className="text-xs text-muted">
          Choose how confirmed tips move from your wallet to M-PESA (sandbox).
        </p>
      </div>

      {settings.isPending ? (
        <Skeleton className="h-24 w-full" />
      ) : settings.isError ? (
        <Alert
          action={
            <Button variant="secondary" onClick={() => settings.refetch()}>
              Try again
            </Button>
          }
        >
          {settings.error.message}
        </Alert>
      ) : (
        <form onSubmit={handleSubmit} className="flex flex-col gap-3">
          <Field
            htmlFor="payout-mode"
            label="Payout mode"
            hint={
              mode === "manual"
                ? "Tips stay in your Tuza wallet until you cash out manually."
                : mode === "instant"
                  ? "Each confirmed tip queues an automatic M-PESA B2C cash-out."
                  : "Confirmed tips queue and sweep together in scheduled batches."
            }
          >
            <select
              id="payout-mode"
              data-testid="payout-mode-select"
              value={mode}
              onChange={(event) => {
                setDraftMode(event.target.value as PayoutMode);
                setSavedNotice(false);
              }}
              className="h-12 w-full rounded-2xl border border-line bg-white px-4 text-base text-ink focus:border-brand focus:ring-2 focus:ring-brand/20 focus:outline-none"
            >
              <option value="manual">Manual (keep in wallet)</option>
              <option value="instant">Instant (per settled tip)</option>
              <option value="batch">Batch (scheduled sweep)</option>
            </select>
          </Field>

          {mode !== "manual" && (
            <Field
              htmlFor="payout-phone"
              label="M-PESA phone (optional)"
              hint={`Leave blank to use your registered number (${settings.data.effective_phone_e164}).`}
            >
              <Input
                id="payout-phone"
                type="tel"
                placeholder={settings.data.effective_phone_e164}
                value={phone}
                onChange={(event) => {
                  setDraftPhone(event.target.value);
                  setSavedNotice(false);
                }}
              />
            </Field>
          )}

          {update.isError && <Alert>{update.error.message}</Alert>}
          {savedNotice && <Alert tone="success">Payout settings saved.</Alert>}

          <Button type="submit" variant="secondary" loading={update.isPending}>
            Save payout settings
          </Button>
        </form>
      )}
    </Card>
  );
}

function EarningsView() {
  const earnings = useEarnings();
  const balance = useBalance();

  return (
    <>
      <div className="flex flex-col gap-2">
        <Link
          href="/feed/"
          className="inline-flex w-fit items-center gap-1 text-sm font-semibold text-brand hover:underline"
        >
          <BackIcon className="size-4" />
          Back to feed
        </Link>
        <PageTitle title="Creator earnings" subtitle="Confirmed tips credited to your wallet." />
      </div>

      <SimulatedLabel />

      <section
        aria-label="Earnings summary"
        className="relative overflow-hidden rounded-3xl bg-ink p-6 text-white shadow-lg"
      >
        <div className="pointer-events-none absolute -top-16 -right-10 size-48 rounded-full bg-brand/40 blur-2xl" />
        <p className="text-sm text-white/70">Total tips earned</p>
        {earnings.isPending ? (
          <Skeleton className="mt-2 h-10 w-44 bg-white/15" />
        ) : earnings.isError ? (
          <p className="mt-2 text-sm text-white/80">Couldn&apos;t load earnings.</p>
        ) : (
          <>
            <p
              className="mt-1 max-w-full text-3xl font-bold tracking-tight break-all tabular-nums sm:text-4xl"
              data-testid="earnings-total"
            >
              {formatKes(earnings.data.total_cents)}
            </p>
            <p className="mt-1 text-sm text-white/75" data-testid="earnings-count">
              {earnings.data.count} {earnings.data.count === 1 ? "tip" : "tips"} confirmed
            </p>
          </>
        )}

        <div className="mt-5 flex items-center justify-between gap-3 border-t border-white/15 pt-4 text-sm">
          <span className="shrink-0 text-white/70">Wallet balance</span>
          {balance.isError ? (
            <Button
              variant="secondary"
              className="h-9 w-auto shrink-0 px-3 text-xs"
              onClick={() => balance.refetch()}
            >
              Retry balance
            </Button>
          ) : (
            <span
              className="max-w-[60%] truncate font-semibold tabular-nums"
              data-testid="earnings-wallet-balance"
            >
              {balance.isPending && !balance.data
                ? "…"
                : balance.data
                  ? formatKes(balance.data.balance_cents)
                  : "…"}
            </span>
          )}
        </div>
      </section>

      <ButtonLink href="/cash-out/">Pay out to M-PESA (sandbox)</ButtonLink>

      <PayoutSettingsCard />

      <Card className="flex flex-col gap-3">
        <h2 className="text-base font-semibold text-ink">Recent tips</h2>
        {earnings.isPending ? (
          <div className="flex flex-col gap-3 py-1" aria-busy="true">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        ) : earnings.isError ? (
          <Alert
            action={
              <Button variant="secondary" onClick={() => earnings.refetch()}>
                Try again
              </Button>
            }
          >
            {earnings.error.message}
          </Alert>
        ) : earnings.data.recent.length === 0 ? (
          <EmptyState
            icon={<SparkIcon className="size-6" />}
            title="No tips yet"
            action={
              <ButtonLink href="/feed/" variant="secondary">
                Browse feed
              </ButtonLink>
            }
          >
            When fans tip your posts, their tips show up here and go straight to your wallet.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {earnings.data.recent.map((line) => (
              <li
                key={line.tip_id}
                className="flex items-start justify-between gap-3 py-3 first:pt-1 last:pb-1"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-full bg-brand-soft text-xs font-bold text-brand-strong uppercase">
                    {line.fan_handle.charAt(0)}
                  </span>
                  <div className="flex min-w-0 flex-col gap-1">
                    <p className="truncate text-sm font-semibold text-ink">@{line.fan_handle}</p>
                    <p className="text-xs text-muted">
                      <span className="break-all">{line.post_id}</span> ·{" "}
                      {formatWhen(line.confirmed_at)}
                    </p>
                    {line.payout_status && <PayoutStatusChip status={line.payout_status} />}
                  </div>
                </div>
                <span className="shrink-0 text-sm font-semibold text-brand-strong tabular-nums">
                  + {formatKes(line.amount_cents)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
