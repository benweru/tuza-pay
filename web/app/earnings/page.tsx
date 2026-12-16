"use client";

import Link from "next/link";

import { SignedInShell } from "@/components/app-shell";
import { BackIcon, SparkIcon } from "@/components/icons";
import { SimulatedLabel } from "@/components/simulated-label";
import { Alert, Button, ButtonLink, Card, EmptyState, PageTitle, Skeleton } from "@/components/ui";
import { useBalance, useEarnings } from "@/lib/api/hooks";
import { formatKes, formatWhen } from "@/lib/format";

export default function EarningsPage() {
  return (
    <SignedInShell>
      <EarningsView />
    </SignedInShell>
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
                className="flex items-center justify-between gap-3 py-3 first:pt-1 last:pb-1"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-brand-soft text-xs font-bold text-brand-strong uppercase">
                    {line.fan_handle.charAt(0)}
                  </span>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-ink">@{line.fan_handle}</p>
                    <p className="truncate text-xs text-muted">
                      {line.post_id} · {formatWhen(line.confirmed_at)}
                    </p>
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
