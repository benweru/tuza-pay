# 027. The mock keeps its payments in Postgres, and recon runs before the demo reset

- Status: Accepted
- Date: 2026-12-23
- Extends: [015](015-reconciliation.md), [021](021-mock-settlement-file.md)

## Context

Reconciliation compares two records: our ledger and what M-PESA says happened. On the demo, the Daraja mock plays M-PESA, and it kept its payments in process memory. Render Free stops the API after 15 idle minutes, so M-PESA's side disappeared and every older top-up looked like `missing_on_rail`. Seeded top-ups had the same problem, because the seed never pushes through the mock.

The nightly reset also ran an hour before recon. Recon therefore saw a fresh seed instead of the day's activity, and the reset deleted earlier recon results.

## Decision

**The mock writes each STK push to its own table, `daraja_mock_payments`.** Only the mock and the demo seed write it. The top-up and ledger code never read or write it. STK Query, the settlement file and Transaction Status read from it, so they give the same answer after a restart.

**The free demo runs recon and the reset in one nightly job, in that order.** GitHub can start scheduled runs late, so two schedules would not guarantee the order. If recon fails to run, the reset still happens, because visitors' phone numbers should not stay.

**The job starts its own copy of the mock.** It reads the same table. Calling Render's copy would let a sleeping or rate-limited API look like missing payments.

**The reset keeps recon runs and breaks for 30 days.** The staff console lists them.

## Consequences

- Recon on the live demo makes the full comparison, and a break means the two records differ.
- Both records share one database. A lost or damaged database affects both sides, which would not be true of a real M-PESA statement.
- Kept breaks can name wallets and top-ups that the reset has since removed.
- B2C payouts, injected settlement rows and access tokens are still in memory. Recon does not query the mock about B2C.
- Top-ups made before this change have no row in the table. Run `demo-reset` once after deploying it.
- The AWS schedules still reset at 03:00 and reconcile at 04:00. Swap them before using that stack again.

## Alternatives considered

- **Skip the rail checks on the free demo.** It removes the false breaks and also the comparison that recon exists to make.
- **Rebuild the mock's records from our top-ups.** The ledger would then be compared with itself and could never disagree.
- **A second free database for the mock.** Truer separation, but another service to run for simulated data.
