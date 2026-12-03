# Ledger correctness

Property-based tests for ledger invariants and manual "broke it on purpose" checks across the ledger, top-ups, history, transfers, outbox worker, and reconciler.

| Field | Value |
| --- | --- |
| Date | 15–21 Oct 2026 |
| Environment | GitHub Actions `api` job, Postgres 16 |
| Commands | `cd api && pytest tests/test_ledger_properties.py tests/test_topups.py tests/test_history.py tests/test_transfers.py tests/test_ledger.py tests/test_ledger_concurrency.py tests/test_outbox.py tests/test_recon.py` |

## Hypothesis properties

`api/tests/test_ledger_properties.py` runs **200 examples** each (`@settings(max_examples=200)`):

| Property | What it generates | What must stay true |
| --- | --- | --- |
| Debits equal credits | Random sequences of float→wallet posts | `trial_totals()` is equal; wallet balance equals the sum of those amounts |
| No negative wallet | One funded wallet, then random send amounts to a second handle (including amounts larger than the balance) | `send` either posts or raises `insufficient_funds`; both wallet balances stay ≥ 0; trial totals still match |
| Idempotent replay | One post, then 1–8 replays of the same key and body | Posting count does not increase; `created` is false; balance is unchanged |

These sit on top of the example-based concurrency tests (100 concurrent sends, 10 concurrent duplicate callbacks, cursor ties).

## "Broke it on purpose"

Each row below is a deliberate one-line deletion run against the suite, confirmed to fail the named test, and then reverted (never merged).

| Change (reverted; never merged) | Test that failed | Why that proves the guard |
| --- | --- | --- |
| Drop `.with_for_update()` on the top-up row in `handle_stk_callback` (`payments/topups.py`) | `test_concurrent_duplicate_callbacks_apply_once` | Ten identical callbacks can all pass the "not yet applied" check and race on status/credit. |
| Encode the history cursor as `created_at` only (drop `journal_entry_id`) | `test_entries_from_one_transaction_share_a_timestamp_and_still_page` | Postings in one transaction share `created_at`; a time-only cursor skips or repeats rows. |
| Skip `lock_accounts` before the sender balance check in `transfers/service.py` | `test_100_concurrent_sends_never_overdraw` | 100 concurrent KES 1 sends from KES 50 succeed more than 50 times and overdraw the wallet. |
| `if False and service.finish(...)` in `outbox/worker.py` `run_one` | `test_a_job_runs_once_and_is_done` | The handler ran but the job never moved to done; `run_one` reported `lease_lost` instead of `DONE`. |
| Skip `_settlement_breaks` in `run_recon` (`recon/service.py`) | `test_orphan_settlement_row_is_missing_on_the_ledger` | Pending STK Query catches our own dropped pushes, but an orphan receipt with no top-up is invisible without the settlement file. |
| `run.unexplained_count = 1` in `run_recon` | `test_a_clean_seed_has_no_breaks` | `ReconReport` reads `run.unexplained_count` from the run row so a lying total fails the test. |

We do **not** claim an automated `mutmut` percentage: the experimental Linux workflow is not part of PR CI and has not produced a published score.

## Coverage

Line coverage is enforced in CI (`pytest --cov=xmoney --cov-report=term-missing --cov-fail-under=80`). See [`hygiene.md`](hygiene.md).
