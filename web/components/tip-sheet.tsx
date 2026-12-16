"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type RefObject } from "react";
import { createPortal } from "react-dom";

import type { FeedPost, Rail, TipSource } from "@/lib/api/client";
import {
  newIdempotencyKey,
  useBalance,
  useRails,
  useStartTip,
  useTipStatus,
} from "@/lib/api/hooks";
import {
  formatKes,
  formatPhone,
  normalizeKenyanPhone,
  parseWholeShillingKesToCents,
} from "@/lib/format";

import { useSignedInUser } from "./app-shell";
import { CheckIcon, CrossIcon, PhoneIcon, WalletIcon } from "./icons";
import { SimulatedLabel } from "./simulated-label";
import { Alert, Button, Field, Input, Spinner, cx } from "./ui";

const PRESETS = [50, 100, 200] as const;

export type TipLockedPayload = {
  post_id: string;
  amount_cents: number;
  source: TipSource;
  phone: string | null;
  rail: Rail | null;
};

export type PostTipAttempt = {
  idempotencyKey: string;
  tipId: string | null;
  submittedSource: TipSource;
  submittedRail: Rail | null;
  lockedPayload: TipLockedPayload | null;
  /** True while the start-tip request may still be in flight (sheet was closed mid-submit). */
  pendingSubmit: boolean;
};

function handleInitials(handle: string): string {
  const parts = handle.split(/[_\s-]+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return handle.slice(0, 2).toUpperCase();
}

function focusables(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), a[href], select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  );
}

function useModalFocus(
  panelRef: RefObject<HTMLDivElement | null>,
  returnFocusRef: RefObject<HTMLElement | null>,
) {
  useEffect(() => {
    const panel = panelRef.current;
    const main = document.querySelector("main");
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    if (main) main.setAttribute("inert", "");

    const returnTarget = returnFocusRef.current;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    if (panel) {
      const first = focusables(panel)[0];
      first?.focus();
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Tab" || !panel) return;
      const elements = focusables(panel);
      if (elements.length === 0) return;
      const first = elements[0];
      const last = elements[elements.length - 1];
      if (event.shiftKey) {
        if (document.activeElement === first) {
          event.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      if (main) main.removeAttribute("inert");
      if (returnTarget?.isConnected) returnTarget.focus();
      else previouslyFocused?.focus();
    };
  }, [panelRef, returnFocusRef]);
}

function initialFormFromAttempt(attempt: PostTipAttempt | undefined, defaultPhone: string) {
  const payload = attempt?.lockedPayload;
  if (!payload) {
    return {
      amount: "100",
      source: "wallet" as TipSource,
      phoneInput: defaultPhone,
      chosenRail: null as Rail | null,
    };
  }
  return {
    amount: String(payload.amount_cents / 100),
    source: payload.source,
    phoneInput: payload.phone ? formatPhone(payload.phone) : defaultPhone,
    chosenRail: payload.rail,
  };
}

export function TipSheet({
  post,
  attempt,
  onAttemptChange,
  onClose,
  returnFocusRef,
}: {
  post: FeedPost;
  attempt?: PostTipAttempt;
  onAttemptChange: (next: PostTipAttempt | undefined) => void;
  onClose: () => void;
  returnFocusRef: RefObject<HTMLElement | null>;
}) {
  const me = useSignedInUser();
  const balance = useBalance();
  const rails = useRails();
  const start = useStartTip();

  const panelRef = useRef<HTMLDivElement>(null);
  const submittingRef = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  const resumeRef = useRef(false);
  const statusHeadingId = useId();

  const defaults = initialFormFromAttempt(attempt, formatPhone(me.phone));
  const [amount, setAmount] = useState(defaults.amount);
  const [source, setSource] = useState<TipSource>(defaults.source);
  const [phoneInput, setPhoneInput] = useState(defaults.phoneInput);
  const [chosenRail, setChosenRail] = useState<Rail | null>(defaults.chosenRail);
  const [touched, setTouched] = useState(false);

  const attemptRef = useRef(attempt);
  useEffect(() => {
    attemptRef.current = attempt;
  }, [attempt]);

  const tipId = attempt?.tipId ?? null;
  const submittedSource = attempt?.submittedSource ?? source;
  const submittedRail = attempt?.submittedRail ?? null;

  useModalFocus(panelRef, returnFocusRef);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const cents = parseWholeShillingKesToCents(amount);
  const validWholeShillings = cents !== null;
  const amountError =
    touched && !validWholeShillings ? "Enter a whole number of shillings, like 100." : null;
  const normalizedPhone = normalizeKenyanPhone(phoneInput);
  const phoneError =
    touched && source === "mpesa" && !normalizedPhone ? "Enter a Kenyan mobile number." : null;
  const rail = chosenRail ?? (rails.data?.default as Rail | undefined) ?? "mock";

  const busy = start.isPending || submitting || (attempt?.pendingSubmit ?? false);

  function mergeAttempt(next: PostTipAttempt) {
    onAttemptChange(next);
  }

  function changed() {
    if (busy || tipId) return;
    onAttemptChange(undefined);
    start.reset();
  }

  function runStart(payload: TipLockedPayload, idempotencyKey: string) {
    if (submittingRef.current) return;
    submittingRef.current = true;
    setSubmitting(true);
    start.mutate(
      { ...payload, idempotencyKey },
      {
        onSuccess: (tip) => {
          const next: PostTipAttempt = {
            idempotencyKey,
            tipId: tip.id,
            submittedSource: payload.source,
            submittedRail: payload.rail,
            lockedPayload: payload,
            pendingSubmit: false,
          };
          attemptRef.current = next;
          mergeAttempt(next);
        },
        onSettled: () => {
          submittingRef.current = false;
          setSubmitting(false);
          const current = attemptRef.current;
          if (current?.pendingSubmit && !current.tipId) {
            mergeAttempt({ ...current, pendingSubmit: false });
          }
        },
      },
    );
  }

  useEffect(() => {
    if (resumeRef.current || !attempt?.pendingSubmit || attempt.tipId || start.isPending) return;
    if (!attempt.lockedPayload) return;
    resumeRef.current = true;
    runStart(attempt.lockedPayload, attempt.idempotencyKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- resume once per open
  }, []);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (submittingRef.current || start.isPending) return;
    setTouched(true);
    if (!validWholeShillings || cents === null) return;
    if (source === "mpesa" && !normalizedPhone) return;

    const idempotencyKey = attempt?.idempotencyKey ?? newIdempotencyKey("tip");
    const lockedRail = source === "mpesa" ? (chosenRail ?? rail) : null;
    const payload: TipLockedPayload = {
      post_id: post.id,
      amount_cents: cents,
      source,
      phone: source === "mpesa" ? normalizedPhone : null,
      rail: lockedRail,
    };

    mergeAttempt({
      idempotencyKey,
      tipId: null,
      submittedSource: source,
      submittedRail: lockedRail,
      lockedPayload: payload,
      pendingSubmit: true,
    });
    runStart(payload, idempotencyKey);
  }

  function handleClose() {
    onClose();
  }

  const formDisabled = busy || !!tipId;

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-ink/50 backdrop-blur-[2px] sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="tip-sheet-title"
      onClick={(event) => {
        if (event.target === event.currentTarget) handleClose();
      }}
    >
      <div
        ref={panelRef}
        className="max-h-[90dvh] w-full max-w-md overflow-y-auto rounded-t-3xl bg-white p-5 pb-[calc(1.25rem+env(safe-area-inset-bottom))] shadow-2xl sm:rounded-3xl sm:pb-5"
      >
        <div className="mb-4 flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-ink text-sm font-bold text-white">
              {handleInitials(post.creator_handle)}
            </span>
            <div className="min-w-0">
              <h2 id="tip-sheet-title" className="truncate text-base font-bold text-ink">
                Tip @{post.creator_handle}
              </h2>
              <p className="truncate text-xs text-muted">{post.caption}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={handleClose}
            aria-label="Close tip sheet"
            className="flex size-9 shrink-0 items-center justify-center rounded-full text-muted hover:bg-surface hover:text-ink"
          >
            <CrossIcon className="size-5" />
          </button>
        </div>

        {tipId ? (
          <TipStatus
            id={tipId}
            creatorHandle={post.creator_handle}
            source={submittedSource}
            rail={submittedRail}
            statusHeadingId={statusHeadingId}
            onClose={() => {
              onAttemptChange(undefined);
              handleClose();
            }}
            onStartNew={() => {
              onAttemptChange(undefined);
              start.reset();
              setAmount("100");
              setSource("wallet");
              setPhoneInput(formatPhone(me.phone));
              setChosenRail(null);
              setTouched(false);
              resumeRef.current = false;
            }}
          />
        ) : (
          <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
            <SimulatedLabel />

            <div className="flex gap-2" role="group" aria-label="Quick tip amounts">
              {PRESETS.map((preset) => {
                const active = cents === preset * 100;
                return (
                  <button
                    key={preset}
                    type="button"
                    disabled={formDisabled}
                    onClick={() => {
                      setAmount(String(preset));
                      changed();
                    }}
                    className={cx(
                      "h-11 flex-1 rounded-2xl border text-sm font-semibold transition",
                      active
                        ? "border-brand bg-brand-soft text-brand-strong"
                        : "border-line bg-white text-ink hover:border-brand/40",
                    )}
                  >
                    KES {preset}
                  </button>
                );
              })}
            </div>

            <Field label="Custom amount" htmlFor="tip-amount" error={amountError}>
              <Input
                id="tip-amount"
                prefix="KES"
                inputMode="numeric"
                className="pl-16 text-xl font-semibold"
                placeholder="100"
                value={amount}
                disabled={formDisabled}
                onChange={(event) => {
                  setAmount(event.target.value);
                  changed();
                }}
                aria-invalid={!!amountError || undefined}
              />
            </Field>

            <fieldset className="flex flex-col gap-2" disabled={formDisabled}>
              <legend className="text-sm font-medium text-ink">Pay with</legend>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  aria-pressed={source === "wallet"}
                  disabled={formDisabled}
                  onClick={() => {
                    setSource("wallet");
                    changed();
                  }}
                  className={cx(
                    "flex min-w-0 flex-col items-start gap-1 rounded-2xl border p-3 text-left transition",
                    source === "wallet"
                      ? "border-brand bg-brand-soft/60 text-brand-strong"
                      : "border-line bg-white text-ink hover:border-brand/40",
                  )}
                >
                  <span className="flex items-center gap-1.5 text-sm font-semibold">
                    <WalletIcon className="size-4 shrink-0" />
                    Wallet
                  </span>
                  <span className="w-full truncate text-xs text-muted">
                    {balance.data ? formatKes(balance.data.balance_cents) : "Available balance"}
                  </span>
                </button>
                <button
                  type="button"
                  aria-pressed={source === "mpesa"}
                  disabled={formDisabled}
                  onClick={() => {
                    setSource("mpesa");
                    changed();
                  }}
                  className={cx(
                    "flex min-w-0 flex-col items-start gap-1 rounded-2xl border p-3 text-left transition",
                    source === "mpesa"
                      ? "border-brand bg-brand-soft/60 text-brand-strong"
                      : "border-line bg-white text-ink hover:border-brand/40",
                  )}
                >
                  <span className="flex items-center gap-1.5 text-sm font-semibold">
                    <PhoneIcon className="size-4 shrink-0" />
                    M-PESA
                  </span>
                  <span className="w-full truncate text-xs text-muted">STK Push prompt</span>
                </button>
              </div>
            </fieldset>

            {source === "mpesa" && (
              <div className="flex flex-col gap-3">
                <Field
                  label="M-PESA phone number"
                  htmlFor="tip-phone"
                  error={phoneError}
                  hint={
                    rail === "mock" ? (
                      <>
                        Mock: <span className="font-mono">…000</span> pays,{" "}
                        <span className="font-mono">…032</span> cancels.
                      </>
                    ) : (
                      "Sends a sandbox STK prompt to this phone."
                    )
                  }
                >
                  <Input
                    id="tip-phone"
                    type="tel"
                    inputMode="tel"
                    autoComplete="tel"
                    placeholder="0712 345 000"
                    value={phoneInput}
                    disabled={formDisabled}
                    onChange={(event) => {
                      setPhoneInput(event.target.value);
                      changed();
                    }}
                    aria-invalid={!!phoneError || undefined}
                  />
                </Field>

                {rails.data && rails.data.rails.length > 1 && (
                  <div className="grid grid-cols-2 gap-1 rounded-full border border-line bg-surface p-1">
                    {rails.data.rails.map((option) => (
                      <button
                        key={option.name}
                        type="button"
                        disabled={formDisabled}
                        onClick={() => {
                          setChosenRail(option.name as Rail);
                          changed();
                        }}
                        className={cx(
                          "h-9 rounded-full text-xs font-semibold transition",
                          option.name === rail
                            ? "bg-brand text-white"
                            : "text-muted hover:text-ink",
                        )}
                      >
                        {option.name === "mock" ? "Mock" : "Daraja sandbox"}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {start.error && <Alert>{start.error.message}</Alert>}

            <Button type="submit" loading={busy} disabled={formDisabled && !busy}>
              {validWholeShillings && cents !== null ? `Pay ${formatKes(cents)}` : "Pay"}
            </Button>
          </form>
        )}
      </div>
    </div>,
    document.body,
  );
}

function TipStatus({
  id,
  creatorHandle,
  source,
  rail,
  statusHeadingId,
  onClose,
  onStartNew,
}: {
  id: string;
  creatorHandle: string;
  source: TipSource;
  rail: Rail | null;
  statusHeadingId: string;
  onClose: () => void;
  onStartNew: () => void;
}) {
  const status = useTipStatus(id);
  const tip = status.data;
  const activeSource = tip?.source ?? source;
  const activeRail = rail;
  const showRefreshError = status.isError && !!tip;

  useEffect(() => {
    if (!tip || tip.status === "pending") {
      document.getElementById(statusHeadingId)?.focus();
    }
  }, [tip, statusHeadingId]);

  const mpesaPendingCopy =
    activeRail === "mock"
      ? "Sandbox: the mock approves it automatically."
      : "Approve the sandbox STK prompt on your phone. No real M-PESA PIN is required.";

  return (
    <section className="flex flex-col items-center gap-4 py-2 text-center" aria-live="polite">
      <SimulatedLabel className="w-full" />

      {showRefreshError && (
        <div className="w-full text-left">
          <Alert
            title="Can't refresh tip status"
            action={
              <Button variant="secondary" onClick={() => status.refetch()}>
                Check again
              </Button>
            }
          >
            {status.error?.message ?? "We could not reach the server."}
          </Alert>
        </div>
      )}

      {status.isError && !tip ? (
        <div className="w-full text-left">
          <Alert
            title="Can't check tip status"
            action={
              <Button variant="secondary" onClick={() => status.refetch()}>
                Check again
              </Button>
            }
          >
            {status.error?.message}
          </Alert>
        </div>
      ) : !tip || tip.status === "pending" ? (
        <div className="flex flex-col items-center gap-4 py-4" data-testid="tip-status-pending">
          <div className="flex size-20 items-center justify-center rounded-full bg-brand-soft text-brand">
            <Spinner className="size-9" />
          </div>
          <div className="flex flex-col gap-1.5">
            <h3
              id={statusHeadingId}
              tabIndex={-1}
              className="text-xl font-bold tracking-tight text-ink outline-none"
            >
              {activeSource === "mpesa" ? "Approve the prompt on your phone" : "Sending your tip"}
            </h3>
            <p className="max-w-xs text-sm break-words text-muted">
              {activeSource === "mpesa"
                ? mpesaPendingCopy
                : `Confirming your tip to @${creatorHandle}…`}
            </p>
          </div>
        </div>
      ) : tip.status === "confirmed" ? (
        <div
          className="flex w-full flex-col items-center gap-4 py-2"
          data-testid="tip-status-confirmed"
        >
          <div className="flex size-20 items-center justify-center rounded-full bg-brand text-white">
            <CheckIcon className="size-10" />
          </div>
          <div className="flex min-w-0 flex-col gap-1 px-2">
            <h3
              id={statusHeadingId}
              tabIndex={-1}
              className="text-xl font-bold tracking-tight break-words text-ink outline-none"
            >
              Tip sent to @{tip.creator_handle}
            </h3>
            <p className="text-base font-semibold text-brand-strong tabular-nums">
              {formatKes(tip.amount_cents)}
            </p>
            {tip.fee_cents !== null && tip.fee_cents > 0 && (
              <p className="text-xs text-muted tabular-nums">Fee {formatKes(tip.fee_cents)}</p>
            )}
          </div>
          <Button onClick={onClose} className="mt-2">
            Done
          </Button>
        </div>
      ) : (
        <div
          className="flex w-full flex-col items-center gap-4 py-2"
          data-testid="tip-status-failed"
        >
          <div className="flex size-20 items-center justify-center rounded-full bg-danger-soft text-danger">
            <CrossIcon className="size-10" />
          </div>
          <div className="flex flex-col gap-1">
            <h3
              id={statusHeadingId}
              tabIndex={-1}
              className="text-xl font-bold tracking-tight text-ink outline-none"
            >
              Tip didn&apos;t go through
            </h3>
            <p className="max-w-xs text-sm break-words text-muted">
              {tip.failure_reason ?? "The payment was declined or could not be completed."}
            </p>
          </div>
          <div className="mt-2 flex w-full flex-col gap-2.5">
            <Button onClick={onStartNew}>Start a new tip</Button>
            <Button variant="secondary" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

/** Keeps polling an in-flight tip after the sheet is dismissed. */
export function TipAttemptPoller({ tipId }: { tipId: string }) {
  useTipStatus(tipId);
  return null;
}
