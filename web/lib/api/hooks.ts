"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  api,
  ApiError,
  newIdempotencyKey,
  unwrap,
  type Cashout,
  type Me,
  type Rail,
  type StaffMe,
  type Tip,
  type TipSource,
  type Topup,
} from "./client";

declare module "@tanstack/react-query" {
  interface Register {
    defaultError: ApiError;
  }
}

export const keys = {
  health: ["health"] as const,
  me: ["me"] as const,
  balance: ["balance"] as const,
  history: ["history"] as const,
  topup: (id: string) => ["topup", id] as const,
  cashout: (id: string) => ["cashout", id] as const,
  feed: ["feed"] as const,
  tip: (id: string) => ["tip", id] as const,
  earnings: ["earnings"] as const,
  payoutSettings: ["payout-settings"] as const,
  rails: ["rails"] as const,
  inbox: (phone: string) => ["inbox", phone] as const,
  staffMe: ["staff-me"] as const,
  consoleUser: (handle: string) => ["console-user", handle] as const,
  consoleLedger: (userId: string) => ["console-ledger", userId] as const,
  consoleJournal: (entryId: string) => ["console-journal", entryId] as const,
  consoleRecon: ["console-recon"] as const,
  consoleReconRuns: ["console-recon-runs"] as const,
  consoleSuspense: ["console-suspense"] as const,
  consoleReversals: ["console-reversals"] as const,
  consoleDlq: ["console-dlq"] as const,
  consoleAudit: ["console-audit"] as const,
};

/**
 * Silently pings `/health` so a sleeping free-tier API starts booting while the
 * visitor reads the landing page. If it takes >2s, surfaces a calm waking notice.
 */
export function useApiWarmup() {
  const [slow, setSlow] = useState(false);
  const query = useQuery({
    queryKey: keys.health,
    queryFn: () => unwrap(api.GET("/health")),
    retry: 2,
    retryDelay: 3_000,
    staleTime: 60_000,
  });

  const isPending = query.isPending || query.isFetching;
  useEffect(() => {
    if (!isPending) return;
    const timer = setTimeout(() => setSlow(true), 2_000);
    return () => clearTimeout(timer);
  }, [isPending]);

  return {
    isWarm: query.isSuccess,
    showWakingNotice: slow && isPending && !query.isSuccess,
  };
}

/** The signed-in user, or null when there is no session. Other errors still throw. */
export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async (): Promise<Me | null> => {
      try {
        return await unwrap(api.GET("/v1/me"));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 60_000,
  });
}

export function useBalance() {
  return useQuery({
    queryKey: keys.balance,
    queryFn: () => unwrap(api.GET("/v1/me/balance")),
  });
}

export function useHistory(pageSize = 20) {
  return useInfiniteQuery({
    queryKey: [...keys.history, pageSize],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/v1/me/transactions", {
          params: { query: { limit: pageSize, cursor: pageParam ?? undefined } },
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}

/** Newest first. The demo shows codes here instead of sending an SMS. */
export function useInbox(phone: string | null, enabled = true) {
  return useQuery({
    queryKey: keys.inbox(phone ?? ""),
    queryFn: () => unwrap(api.GET("/v1/sandbox/inbox", { params: { query: { phone: phone! } } })),
    enabled: enabled && !!phone,
    refetchInterval: 3_000,
  });
}

export function useRegister() {
  return useMutation({
    mutationFn: (body: { handle: string; phone: string; pin: string }) =>
      unwrap(api.POST("/v1/users", { body })),
  });
}

export function useStartSignIn() {
  return useMutation({
    mutationFn: (body: { phone: string; pin: string }) =>
      unwrap(api.POST("/v1/auth/sign-in", { body })),
  });
}

export function useVerifySignIn() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { challenge_id: string; code: string }) =>
      unwrap(api.POST("/v1/auth/verify", { body })),
    onSuccess: (me) => {
      resetWallet(queryClient);
      queryClient.setQueryData(keys.me, me);
    },
  });
}

export function useDemoSignIn() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (handle: string = "amina") =>
      unwrap(api.POST("/v1/auth/demo-sign-in", { body: { handle } })),
    onSuccess: (me) => {
      resetWallet(queryClient);
      queryClient.setQueryData(keys.me, me);
    },
  });
}

export function useSignOut() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/v1/auth/sign-out")),
    onSettled: () => {
      resetWallet(queryClient);
      queryClient.setQueryData(keys.me, null);
    },
  });
}

export function useStaffMe() {
  return useQuery({
    queryKey: keys.staffMe,
    queryFn: async (): Promise<StaffMe | null> => {
      try {
        return await unwrap(api.GET("/v1/console/me"));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 60_000,
  });
}

export function useStaffSignIn() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { handle: string; pin: string }) =>
      unwrap(api.POST("/v1/console/sign-in", { body })),
    onSuccess: (staff) => {
      queryClient.setQueryData(keys.staffMe, staff);
    },
  });
}

export function useStaffSignOut() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/v1/console/sign-out")),
    onSettled: () => {
      queryClient.setQueryData(keys.staffMe, null);
      queryClient.removeQueries({ queryKey: ["console-user"] });
      queryClient.removeQueries({ queryKey: ["console-ledger"] });
      queryClient.removeQueries({ queryKey: ["console-journal"] });
      queryClient.removeQueries({ queryKey: keys.consoleRecon });
      queryClient.removeQueries({ queryKey: keys.consoleReconRuns });
      queryClient.removeQueries({ queryKey: keys.consoleSuspense });
      queryClient.removeQueries({ queryKey: keys.consoleReversals });
      queryClient.removeQueries({ queryKey: keys.consoleDlq });
      queryClient.removeQueries({ queryKey: keys.consoleAudit });
    },
  });
}

export function useConsoleUser(handle: string | null) {
  return useQuery({
    queryKey: keys.consoleUser(handle ?? ""),
    enabled: !!handle,
    queryFn: () => unwrap(api.GET("/v1/console/users", { params: { query: { handle: handle! } } })),
  });
}

export function useConsoleUserLedger(userId: string | null) {
  return useQuery({
    queryKey: keys.consoleLedger(userId ?? ""),
    enabled: !!userId,
    queryFn: () =>
      unwrap(
        api.GET("/v1/console/users/{user_id}/ledger", {
          params: { path: { user_id: userId! } },
        }),
      ),
  });
}

export function useConsoleJournal(entryId: string | null) {
  return useQuery({
    queryKey: keys.consoleJournal(entryId ?? ""),
    enabled: !!entryId,
    queryFn: () =>
      unwrap(
        api.GET("/v1/console/journal/{entry_id}", {
          params: { path: { entry_id: entryId! } },
        }),
      ),
  });
}

export function useConsoleRecon() {
  return useQuery({
    queryKey: keys.consoleRecon,
    queryFn: () => unwrap(api.GET("/v1/console/recon/latest")),
  });
}

export function useConsoleReconRuns() {
  return useQuery({
    queryKey: keys.consoleReconRuns,
    queryFn: () => unwrap(api.GET("/v1/console/recon/runs")),
  });
}

export function useConsoleSuspense() {
  return useQuery({
    queryKey: keys.consoleSuspense,
    queryFn: () => unwrap(api.GET("/v1/console/suspense")),
  });
}

export function useApplySuspense() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ itemId, handle, reason }: { itemId: string; handle: string; reason: string }) =>
      unwrap(
        api.POST("/v1/console/suspense/{item_id}/apply", {
          params: { path: { item_id: itemId } },
          body: { handle, reason },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.consoleSuspense });
      void queryClient.invalidateQueries({ queryKey: keys.consoleAudit });
      void queryClient.invalidateQueries({ queryKey: ["console-user"] });
      void queryClient.invalidateQueries({ queryKey: ["console-ledger"] });
    },
  });
}

export function useRefundSuspense() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ itemId, reason }: { itemId: string; reason: string }) =>
      unwrap(
        api.POST("/v1/console/suspense/{item_id}/refund", {
          params: { path: { item_id: itemId } },
          body: { reason },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.consoleSuspense });
      void queryClient.invalidateQueries({ queryKey: keys.consoleAudit });
    },
  });
}

export function useConsoleReversals(entryId?: string | null) {
  return useQuery({
    queryKey: [...keys.consoleReversals, entryId ?? "all"] as const,
    queryFn: () =>
      unwrap(
        api.GET("/v1/console/reversals", {
          params: {
            query: entryId ? { original_journal_entry_id: entryId } : { status: "proposed" },
          },
        }),
      ),
  });
}

export function useProposeReversal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { original_journal_entry_id: string; reason: string }) =>
      unwrap(api.POST("/v1/console/reversals", { body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.consoleReversals });
      void queryClient.invalidateQueries({ queryKey: keys.consoleAudit });
      void queryClient.invalidateQueries({ queryKey: ["console-ledger"] });
      void queryClient.invalidateQueries({ queryKey: ["console-journal"] });
    },
  });
}

export function useApproveReversal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (reversalId: string) =>
      unwrap(
        api.POST("/v1/console/reversals/{reversal_id}/approve", {
          params: { path: { reversal_id: reversalId } },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.consoleReversals });
      void queryClient.invalidateQueries({ queryKey: keys.consoleAudit });
      void queryClient.invalidateQueries({ queryKey: ["console-ledger"] });
    },
  });
}

export function useRejectReversal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ reversalId, reason }: { reversalId: string; reason: string }) =>
      unwrap(
        api.POST("/v1/console/reversals/{reversal_id}/reject", {
          params: { path: { reversal_id: reversalId } },
          body: { reason },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.consoleReversals });
      void queryClient.invalidateQueries({ queryKey: keys.consoleAudit });
    },
  });
}

export function useConsoleDlq() {
  return useQuery({
    queryKey: keys.consoleDlq,
    queryFn: () => unwrap(api.GET("/v1/console/outbox/dlq")),
  });
}

export function useReplayDlq() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) =>
      unwrap(
        api.POST("/v1/console/outbox/{job_id}/replay", {
          params: { path: { job_id: jobId } },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.consoleDlq });
      void queryClient.invalidateQueries({ queryKey: keys.consoleAudit });
    },
  });
}

export function useConsoleAudit() {
  return useQuery({
    queryKey: keys.consoleAudit,
    queryFn: () => unwrap(api.GET("/v1/console/audit")),
  });
}

export function useTransferQuote(amountCents: number | null) {
  return useQuery({
    queryKey: ["transfer-quote", amountCents] as const,
    enabled: amountCents !== null && amountCents > 0,
    queryFn: () =>
      unwrap(
        api.GET("/v1/transfers/quote", {
          params: { query: { amount_cents: amountCents! } },
        }),
      ),
  });
}

export function useLookupHandle() {
  return useMutation({
    mutationFn: (handle: string) =>
      unwrap(api.GET("/v1/handles/{handle}", { params: { path: { handle } } })),
  });
}

/** One key per confirmed send, so a retried request can never send twice. */
export function useSend() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      idempotencyKey,
      ...body
    }: {
      to: string;
      amount_cents: number;
      note?: string | null;
      idempotencyKey: string;
    }) =>
      unwrap(
        api.POST("/v1/transfers", {
          body,
          params: { header: { "Idempotency-Key": idempotencyKey } },
        }),
      ),
    onSuccess: () => refreshWallet(queryClient),
  });
}

export function useStartTopup() {
  return useMutation({
    mutationFn: ({
      idempotencyKey,
      ...body
    }: {
      amount_cents: number;
      phone?: string | null;
      rail?: Rail;
      idempotencyKey: string;
    }) =>
      unwrap(
        api.POST("/v1/topups", { body, params: { header: { "Idempotency-Key": idempotencyKey } } }),
      ),
  });
}

/** The rails this deployment offers for top-ups, default first. */
export function useRails() {
  return useQuery({
    queryKey: keys.rails,
    queryFn: () => unwrap(api.GET("/v1/payment-rails")),
    staleTime: 5 * 60_000,
  });
}

export function useStartCashout() {
  return useMutation({
    mutationFn: ({
      idempotencyKey,
      ...body
    }: {
      amount_cents: number;
      phone?: string | null;
      rail?: Rail;
      idempotencyKey: string;
    }) =>
      unwrap(
        api.POST("/v1/cashouts", {
          body,
          params: { header: { "Idempotency-Key": idempotencyKey } },
        }),
      ),
  });
}

const FINAL_TOPUP = new Set(["succeeded", "failed", "expired"]);
const FINAL_CASHOUT = new Set(["succeeded", "failed"]);
const FINAL_TIP = new Set(["confirmed", "failed"]);

export function isFinalTopup(topup: Topup | undefined): boolean {
  return !!topup && FINAL_TOPUP.has(topup.status);
}

/** Poll a top-up until M-PESA gives a final answer, then refresh the balance once. */
export function useTopupStatus(id: string | null) {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: keys.topup(id ?? ""),
    enabled: !!id,
    queryFn: async () => {
      const topup = await unwrap(
        api.GET("/v1/topups/{topup_id}", { params: { path: { topup_id: id! } } }),
      );
      if (isFinalTopup(topup)) refreshWallet(queryClient);
      return topup;
    },
    refetchInterval: (query) => (isFinalTopup(query.state.data) ? false : 1_500),
  });
}

export function isFinalCashout(cashout: Cashout | undefined): boolean {
  return !!cashout && FINAL_CASHOUT.has(cashout.status);
}

/** Poll a cash-out until it succeeds, fails, or expires (then keep showing the expiry). */
export function useCashoutStatus(id: string | null) {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: keys.cashout(id ?? ""),
    enabled: !!id,
    queryFn: async () => {
      const cashout = await unwrap(
        api.GET("/v1/cashouts/{cashout_id}", { params: { path: { cashout_id: id! } } }),
      );
      if (isFinalCashout(cashout) || cashout.status === "expired") refreshWallet(queryClient);
      return cashout;
    },
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (!status || FINAL_CASHOUT.has(status) || status === "expired") return false;
      return 1_500;
    },
  });
}

export function useFeed() {
  return useQuery({
    queryKey: keys.feed,
    queryFn: () => unwrap(api.GET("/v1/feed")),
  });
}

export function useStartTip() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      idempotencyKey,
      ...body
    }: {
      post_id: string;
      amount_cents: number;
      source: TipSource;
      phone?: string | null;
      rail?: Rail | null;
      idempotencyKey: string;
    }) =>
      unwrap(
        api.POST("/v1/tips", {
          body,
          params: { header: { "Idempotency-Key": idempotencyKey } },
        }),
      ),
    onSuccess: (tip) => {
      queryClient.setQueryData(keys.tip(tip.id), tip);
      if (isFinalTip(tip)) {
        refreshWallet(queryClient);
        void queryClient.invalidateQueries({ queryKey: keys.earnings });
      }
    },
  });
}

export function isFinalTip(tip: Tip | undefined): boolean {
  return !!tip && FINAL_TIP.has(tip.status);
}

/** Poll a tip until confirmed or failed, then refresh wallet balance, history, and earnings. */
export function useTipStatus(id: string | null) {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: keys.tip(id ?? ""),
    enabled: !!id,
    queryFn: async () => {
      const tip = await unwrap(api.GET("/v1/tips/{tip_id}", { params: { path: { tip_id: id! } } }));
      if (isFinalTip(tip)) {
        refreshWallet(queryClient);
        void queryClient.invalidateQueries({ queryKey: keys.earnings });
      }
      return tip;
    },
    refetchInterval: (query) => (isFinalTip(query.state.data) ? false : 1_500),
  });
}

export function useEarnings() {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: keys.earnings,
    queryFn: async () => {
      void queryClient.invalidateQueries({ queryKey: keys.balance });
      return unwrap(api.GET("/v1/creator/earnings"));
    },
    refetchInterval: 5_000,
  });
}

export function usePayoutSettings() {
  return useQuery({
    queryKey: keys.payoutSettings,
    queryFn: () => unwrap(api.GET("/v1/creator/payout-settings")),
  });
}

export function useUpdatePayoutSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { mode: "manual" | "instant" | "batch"; phone?: string | null }) =>
      unwrap(api.PUT("/v1/creator/payout-settings", { body })),
    onSuccess: (updated) => {
      queryClient.setQueryData(keys.payoutSettings, updated);
      void queryClient.invalidateQueries({ queryKey: keys.earnings });
    },
  });
}

export { newIdempotencyKey };

function refreshWallet(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: keys.balance });
  void queryClient.invalidateQueries({ queryKey: keys.history });
}

function resetWallet(queryClient: QueryClient) {
  queryClient.removeQueries({ queryKey: keys.balance });
  queryClient.removeQueries({ queryKey: keys.history });
  queryClient.removeQueries({ queryKey: keys.earnings });
  queryClient.removeQueries({ queryKey: keys.payoutSettings });
}
