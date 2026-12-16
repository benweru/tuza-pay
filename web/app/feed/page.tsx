"use client";

import Link from "next/link";
import { useRef, useState } from "react";

import { SignedInShell, useSignedInUser } from "@/components/app-shell";
import { FeedIcon, SparkIcon } from "@/components/icons";
import { SimulatedLabel } from "@/components/simulated-label";
import { TipAttemptPoller, TipSheet, type PostTipAttempt } from "@/components/tip-sheet";
import { Alert, Button, EmptyState, PageTitle, Skeleton, cx } from "@/components/ui";
import type { FeedPost } from "@/lib/api/client";
import { useFeed } from "@/lib/api/hooks";
import { formatRelativeTime } from "@/lib/format";

const MEDIA_THEMES = [
  {
    bg: "from-emerald-800 via-teal-700 to-emerald-500",
    avatar: "bg-emerald-900 text-emerald-50",
    tag: "Kitchen notes",
  },
  {
    bg: "from-amber-700 via-orange-600 to-amber-400",
    avatar: "bg-amber-900 text-amber-50",
    tag: "Street frame",
  },
  {
    bg: "from-slate-900 via-cyan-800 to-teal-500",
    avatar: "bg-slate-900 text-slate-50",
    tag: "City dusk",
  },
  {
    bg: "from-rose-800 via-orange-700 to-amber-500",
    avatar: "bg-rose-950 text-rose-50",
    tag: "Fresh plate",
  },
] as const;

function handleInitials(handle: string): string {
  const parts = handle.split(/[_\s-]+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return handle.slice(0, 2).toUpperCase();
}

function themeForPost(id: string, index: number) {
  let hash = index;
  for (let i = 0; i < id.length; i += 1) {
    hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
  }
  return MEDIA_THEMES[hash % MEDIA_THEMES.length];
}

export default function FeedPage() {
  return (
    <SignedInShell>
      <Feed />
    </SignedInShell>
  );
}

function Feed() {
  const me = useSignedInUser();
  const feed = useFeed();
  const [activePost, setActivePost] = useState<FeedPost | null>(null);
  const [attemptsByPostId, setAttemptsByPostId] = useState<Record<string, PostTipAttempt>>({});
  const tipInvokerRef = useRef<HTMLButtonElement | null>(null);

  function setAttemptForPost(postId: string, attempt: PostTipAttempt | undefined) {
    setAttemptsByPostId((prev) => {
      const next = { ...prev };
      if (attempt === undefined) delete next[postId];
      else next[postId] = attempt;
      return next;
    });
  }

  return (
    <>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <PageTitle title="Feed" subtitle="Tip creators directly from your wallet or M-PESA." />
        </div>
        <Link
          href="/earnings/"
          className="inline-flex h-10 shrink-0 items-center rounded-full border border-line bg-white px-4 text-sm font-semibold text-ink shadow-[0_1px_2px_rgb(0_0_0/0.04)] transition hover:border-brand/40 hover:text-brand"
        >
          Earnings
        </Link>
      </div>

      <SimulatedLabel />

      {feed.isPending ? (
        <div className="flex flex-col gap-4" aria-busy="true" aria-label="Loading feed">
          <Skeleton className="h-80 w-full rounded-3xl" />
          <Skeleton className="h-80 w-full rounded-3xl" />
        </div>
      ) : feed.isError ? (
        <Alert
          title="Can't load the feed"
          action={
            <Button variant="secondary" onClick={() => feed.refetch()}>
              Try again
            </Button>
          }
        >
          {feed.error.message}
        </Alert>
      ) : feed.data.posts.length === 0 ? (
        <EmptyState icon={<FeedIcon className="size-6" />} title="No posts yet">
          Creator posts will appear here as soon as they are published.
        </EmptyState>
      ) : (
        <div className="flex flex-col gap-4">
          {feed.data.posts.map((post, index) => (
            <PostCard
              key={post.id}
              post={post}
              index={index}
              isOwnPost={me.handle === post.creator_handle}
              onTip={(invoker) => {
                tipInvokerRef.current = invoker;
                setActivePost(post);
              }}
            />
          ))}
        </div>
      )}

      {Object.values(attemptsByPostId).map(
        (attempt) =>
          attempt.tipId && <TipAttemptPoller key={attempt.tipId} tipId={attempt.tipId} />,
      )}

      {activePost && (
        <TipSheet
          post={activePost}
          attempt={attemptsByPostId[activePost.id]}
          onAttemptChange={(next) => setAttemptForPost(activePost.id, next)}
          returnFocusRef={tipInvokerRef}
          onClose={() => setActivePost(null)}
        />
      )}
    </>
  );
}

function PostCard({
  post,
  index,
  isOwnPost,
  onTip,
}: {
  post: FeedPost;
  index: number;
  isOwnPost: boolean;
  onTip: (invoker: HTMLButtonElement | null) => void;
}) {
  const theme = themeForPost(post.id, index);
  return (
    <article
      className="overflow-hidden rounded-3xl border border-line bg-white shadow-[0_1px_2px_rgb(0_0_0/0.04)]"
      data-testid={`feed-post-${post.id}`}
    >
      <header className="flex items-center justify-between gap-3 px-4 pt-4 pb-3">
        <div className="flex min-w-0 items-center gap-3">
          <span
            className={cx(
              "flex size-10 shrink-0 items-center justify-center rounded-full text-sm font-bold tracking-tight",
              theme.avatar,
            )}
          >
            {handleInitials(post.creator_handle)}
          </span>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-ink">@{post.creator_handle}</p>
            <p className="text-xs text-muted">{formatRelativeTime(post.posted_at)}</p>
          </div>
        </div>
      </header>

      <div
        aria-hidden
        className={cx(
          "relative mx-4 flex aspect-[16/10] flex-col justify-between overflow-hidden rounded-2xl bg-gradient-to-br p-4 text-white",
          theme.bg,
        )}
      >
        <div className="pointer-events-none absolute -top-10 -right-10 size-36 rounded-full bg-white/15 blur-2xl" />
        <div className="pointer-events-none absolute -bottom-12 -left-8 size-32 rounded-full bg-black/15 blur-2xl" />
        <span className="relative w-fit rounded-full bg-black/20 px-3 py-1 text-xs font-medium backdrop-blur-sm">
          {theme.tag}
        </span>
        <p className="relative max-w-[85%] break-words text-lg leading-snug font-semibold tracking-tight text-white/95">
          @{post.creator_handle}
        </p>
      </div>

      <p className="min-w-0 px-4 pt-3.5 text-sm leading-relaxed break-words text-ink">
        {post.caption}
      </p>

      <div className="px-4 pt-3.5 pb-4">
        {isOwnPost ? (
          <Link
            href="/earnings/"
            className="inline-flex h-11 w-full items-center justify-center rounded-2xl border border-line bg-surface px-4 text-sm font-semibold text-ink transition hover:border-brand/40"
          >
            View earnings on your posts
          </Link>
        ) : (
          <Button
            type="button"
            aria-label="Tip"
            onClick={(event) => onTip(event.currentTarget)}
            className="h-11 min-w-0 rounded-2xl text-sm"
            data-testid={`tip-button-${post.id}`}
          >
            <SparkIcon className="size-4 shrink-0" />
            <span className="min-w-0 truncate">Tip @{post.creator_handle}</span>
          </Button>
        )}
      </div>
    </article>
  );
}
