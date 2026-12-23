"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { ShieldIcon, SparkIcon, TopUpIcon } from "@/components/icons";
import { PublicShell } from "@/components/public-shell";
import { Alert, Button, ButtonLink } from "@/components/ui";
import { useApiWarmup, useDemoSignIn, useMe } from "@/lib/api/hooks";

const FEATURES = [
  {
    icon: SparkIcon,
    title: "Tip from the feed",
    body: "Open a creator's post, tap Tip, and choose an amount. It goes to their @handle.",
  },
  {
    icon: TopUpIcon,
    title: "Pay with M-PESA or your wallet",
    body: "Use your balance or an STK prompt. The tip counts once M-PESA confirms the payment.",
  },
  {
    icon: ShieldIcon,
    title: "Built like a real wallet",
    body: "A double-entry ledger in Postgres that cannot be unbalanced, and no overdrafts.",
  },
] as const;

export default function Welcome() {
  const warmup = useApiWarmup();
  const me = useMe();
  const demoSignIn = useDemoSignIn();
  const router = useRouter();
  useEffect(() => {
    if (me.data) router.replace("/feed/");
  }, [me.data, router]);

  return (
    <PublicShell>
      <section className="flex flex-col gap-4 pt-4">
        <p className="w-fit rounded-full bg-brand-soft px-3 py-1 text-xs font-semibold text-brand-strong">
          Sandbox demo · KES
        </p>
        <h1 className="text-4xl leading-[1.05] font-extrabold tracking-tight">
          Scroll the feed. <span className="text-brand">Tip creators</span> you love.
        </h1>
        <p className="text-base text-muted">
          Tuza is Swahili for “reward”. Tip a creator&apos;s @handle from your wallet or M-PESA.
          This is a simulated demo. Nothing here moves real money.
        </p>
      </section>

      <div className="flex flex-col gap-3">
        <Button
          type="button"
          loading={demoSignIn.isPending}
          onClick={() => demoSignIn.mutate("amina", { onSuccess: () => router.replace("/feed/") })}
        >
          {demoSignIn.isPending && !warmup.isWarm ? "Waking demo server…" : "Try demo as @amina"}
        </Button>
        {warmup.showWakingNotice && (
          <p className="text-center text-xs text-muted" role="status">
            Waking up the free-tier demo server (~30–50s on first visit)…
          </p>
        )}
        {demoSignIn.error && <Alert>{demoSignIn.error.message}</Alert>}
        <ButtonLink href="/register/" variant="secondary">
          Create a wallet
        </ButtonLink>
        <ButtonLink href="/sign-in/" variant="ghost">
          I already have one
        </ButtonLink>
      </div>

      <ul className="flex flex-col gap-3">
        {FEATURES.map(({ icon: FeatureIcon, title, body }) => (
          <li key={title} className="flex gap-4 rounded-3xl border border-line bg-white p-4">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-2xl bg-brand-soft text-brand">
              <FeatureIcon className="size-5" />
            </span>
            <span className="flex flex-col gap-0.5">
              <span className="font-semibold">{title}</span>
              <span className="text-sm text-muted">{body}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className="text-center text-sm text-muted">
        Staff?{" "}
        <Link href="/console/sign-in/" className="font-semibold text-brand">
          Open the operations console
        </Link>
      </p>
    </PublicShell>
  );
}
