-- Ledger drift checks after a local k6 run (compose Postgres).
-- trial_totals: debit sum must equal credit sum.
SELECT
  coalesce(sum(amount_cents) FILTER (WHERE direction = 'debit'), 0) AS debits,
  coalesce(sum(amount_cents) FILTER (WHERE direction = 'credit'), 0) AS credits,
  coalesce(sum(amount_cents) FILTER (WHERE direction = 'debit'), 0)
    - coalesce(sum(amount_cents) FILTER (WHERE direction = 'credit'), 0) AS trial_drift
FROM postings;

-- Wallet running columns vs SUM(postings). Must be 0 rows.
SELECT count(*) AS wallet_running_mismatches
FROM ledger_accounts a
WHERE a.owner_user_id IS NOT NULL
  AND (
    a.running_debit_cents IS DISTINCT FROM (
      SELECT coalesce(sum(p.amount_cents), 0)
      FROM postings p
      WHERE p.account_id = a.id AND p.direction = 'debit'
    )
    OR a.running_credit_cents IS DISTINCT FROM (
      SELECT coalesce(sum(p.amount_cents), 0)
      FROM postings p
      WHERE p.account_id = a.id AND p.direction = 'credit'
    )
  );
