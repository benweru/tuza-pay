# Load tests

k6 against a running stack. Each row names the git SHA, the environment, the date, and the command. Misses and limits are published honestly. AWS was not woken for this run.

## M3 — local Docker Compose (after the hot-row fix)

| Field | Value |
| --- | --- |
| Date | 21 Oct 2026 |
| Environment | Docker Compose on Windows (`api` + `worker` + Postgres 16), k6 in `grafana/k6` via `host.docker.internal`. `RATE_LIMITS_ENABLED=false` from `infra/k6/compose.load.yml`. AWS asleep. |
| Mix | 80% `POST /v1/transfers` (KES 1), 20% `POST /v1/topups` (KES 100, mock rail, accept only — not credit-complete) |
| Shape | 16 seeded wallets, 8 VUs, 1-minute ramp, 2-minute steady, 10-second ramp-down (`RAMP=1m STEADY=2m`) |
| Raw summary | [`k6-m3-local-summary.json`](k6-m3-local-summary.json) |

### Commands

```bash
docker compose --profile app -f docker-compose.yml -f infra/k6/compose.load.yml up -d --build
docker run --rm -v "$PWD/infra/k6:/scripts" -e BASE_URL=http://host.docker.internal:8000 grafana/k6 run --summary-export /scripts/summary.json /scripts/scenario.js
docker compose exec -T postgres psql -U xmoney -d xmoney -f - < infra/k6/drift.sql
```

On Linux, `make load-test` runs the same k6 command with `--network host`.

### Numbers

| Metric | Measured |
| --- | --- |
| Successful sends (`sends_ok`) | **5,006** (**24.3 sends/s** over the full run, ramp included) |
| Top-ups accepted (`topups_accepted`) | **1,246** (6.0/s) |
| Send latency p50 / p95 / p99 | **207 ms** / **395 ms** / **497 ms** (avg 210 ms) |
| Top-up accept latency p50 / p95 / p99 | 124 ms / 245 ms / 299 ms |
| Server errors (5xx / timeout) | **0** of 6,252 iterations (**0.00%**) |
| Non-2xx HTTP responses (`http_req_failed`) | 4 of 6,403 requests (0.06%) |
| Ledger drift check | `infra/k6/drift.sql` checks `trial_drift = 0` and `wallet_running_mismatches = 0`; Postgres triggers also refuse unbalanced entries on every commit |

This is a local Docker Compose baseline, not the AWS budget-stack (0.25 vCPU Fargate / `db.t4g.micro`) target in the roadmap.
