# 028. Social backend: posts, follows, and public tip messages

- Status: Accepted
- Date: 2026-12-29
- Extends: [023](023-creator-tips.md)

## Context

Tuza is moving from a wallet-first demo to a social feed where fans tip creators on posts. The current feed is a hardcoded tuple of four posts, and a tip has no public message. The live demo already has `@amina` and the other seed wallets, so a seed that returns early when those wallets exist would leave the feed empty after this change. The public staff PIN is in the runbook, so staff must not be able to restore hidden content from the console.

This is still a sandbox prototype. It cannot move real money.

## Decision

**Posts live in Postgres.** Migration `0022_social` adds `posts`, `post_likes`, `comments`, `follows`, `profiles`, `media`, and `content_reports`. `posts.id` stays `String(40)` so the four seed ids stay `post_shiku_pilau`, `post_lens_uhuru`, `post_shiku_mandazi`, and `post_lens_karura`. `posts.creator_handle` is not a users foreign key, so a seed post can exist before its creator is registered. `media` is table-only in this PR.

**The unsigned feed keeps working.** `GET /v1/feed` with no query still returns every visible post with `id`, `creator_handle`, `caption`, and `posted_at`. Paging applies only when `limit` or `cursor` is sent. `tab=following` needs a session. A missing or invalid session cookie is treated as signed out.

**A tip may carry a message of up to 140 characters.** The message is stored on `tips` and is public on the post only after the tip is confirmed and `tips.hidden_at` is empty. Pending, failed, and message-less tips stay private. `_request_hash` adds the message only when the trimmed value is non-empty, so an old tip request without a message still matches its idempotency key. `create_tip` replays an existing key before it checks whether the post is hidden. A hidden post refuses a new tip; a tip that already started still settles.

**Moderation hides content; it does not restore it.** Three reports from different accounts set `hidden_at`. A second report from the same account does not count again. Authors hide their own posts and comments. Creators hide comments and tip messages on their posts. Staff `POST /v1/console/content/hide` sets `hidden_at` and writes the tamper-evident staff audit log. There is no restore route. The shared `@amina` demo profile cannot be edited.

**Seed and reset.** `seed_social` inserts missing profiles and the four posts, and fills the message on the existing confirmed `post_shiku_pilau` tip when that tip exists. It runs even when `@amina` already exists, and it is safe to run twice. The nightly reset truncates the social tables with the rest of the demo and seeds them again. Demo wallet balances stay the same.

## Consequences

- The current feed page and tip sheet keep working without a new UI.
- Photo upload, the composer, and a posting off switch stay for a later PR.
- Hidden content stays hidden until the nightly reset brings the seed posts back.
- Ledger, fee, reconciliation, and payout code are unchanged.

## Alternatives considered

- **Keep the static feed tuple and add social tables beside it.** Rejected because a visitor-created post could not be tipped, and the live database would keep serving stale captions.
- **Let staff restore hidden content.** Rejected because the public runbook publishes the `@ops` PIN.
- **Hash a missing tip message as `null`.** Rejected because existing idempotency keys would stop matching.
