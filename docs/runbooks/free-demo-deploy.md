# Runbook: $0/month portfolio demo (Neon + Render)

The repo keeps its full AWS Terraform stack (`infra/terraform/`) as infrastructure-as-code evidence, but even an idle AWS deployment carries a ~$4–6/month floor (RDS disk, Secrets Manager, KMS), and an awake ALB + Fargate stack costs ~$40–57/month.

This runbook deploys the exact same application for **$0/month** with no credit card required:

- **Database:** Neon Free (PostgreSQL 16, auto-suspends after 5 minutes idle, wakes automatically in ~1s).
- **API + embedded outbox worker:** Render Free Web Service (builds `api/Dockerfile`, sleeps after 15 minutes idle, takes about a minute to wake).
- **Frontend + `/api/*` rewrite:** Render Static Site (serves `web/out/`, never sleeps, same-origin cookies).

Live: <https://tuza-pay.onrender.com> (site) and <https://tuza-pay-api.onrender.com> (API).

---

## 1. Create the database on Neon ($0)

1. Sign in at [neon.tech](https://neon.tech) and create a project (region: **AWS US East 1 (N. Virginia)**, to sit next to the Render API; PostgreSQL **16**).
2. Copy the **pooled or direct connection string** (either works; direct is simplest for Alembic).
3. Paste it into a private note and change the start from `postgresql://` to `postgresql+psycopg://`. Nothing changes in Neon; the edited string goes into Render in step 2:
   ```text
   postgresql+psycopg://<user>:<password>@<host>/<db>?sslmode=require
   ```
4. Keep this string for step 2. Do not commit it.

---

## 2. Create the API Web Service on Render ($0)

1. Sign in at [render.com](https://render.com) → **New → Web Service** → connect your GitHub repo (`benweru/tuza-pay`).
2. Configure the service:
   - **Branch:** `main`
   - **Root Directory:** `api`
   - **Region:** `Virginia`
   - **Runtime:** `Docker` (uses `api/Dockerfile`)
   - **Instance Type:** `Free`
   - **Health Check Path:** `/health`
3. Add these **Environment Variables** (never put real Safaricom production keys here; the API refuses to start outside sandbox mode):

| Variable | Value | Why |
| --- | --- | --- |
| `SANDBOX_MODE` | `true` | Required; API refuses to start otherwise. |
| `DATABASE_URL` | `postgresql+psycopg://...?sslmode=require` | From Neon step 1. |
| `EMBEDDED_OUTBOX_WORKER` | `true` | Runs the outbox worker loop in a background thread inside the single free container. |
| `AUTO_SEED_DEMO` | `true` | Seeds `@amina`, `@baraka`, `@wanjiku`, and staff `@ops` on startup if the database is empty. |
| `CONSOLE_MONEY_MOVING_ENABLED` | `false` | Required on public HTTPS (ADR 019). |
| `DARAJA_MOCK_CONTROL_ENABLED` | `false` | Stops visitors from changing the mock's global behavior. |
| `DEMO_LOGIN_ENABLED` | `true` | Enables the one-click **Try demo as `@amina`** button. |
| `SESSION_COOKIE_SECURE` | `true` | Marks session cookies `Secure` over HTTPS. |
| `TRUSTED_PROXY_HOPS` | `2` | Static-site rewrite + API proxy hops, for rate limiting. |
| `PUBLIC_BASE_URL` | `https://tuza-pay.onrender.com/api` | The website's address plus `/api`. |
| `DARAJA_MOCK_BASE_URL` | `http://127.0.0.1:10000/sandbox/daraja` | Render's default `PORT` is `10000`; mock calls itself inside the container. |
| `DARAJA_MOCK_CALLBACK_BASE_URL` | `http://127.0.0.1:10000` | Mock callbacks stay inside the container. |
| `STK_CALLBACK_TOKEN` | *(32 random hex chars)* | Run `openssl rand -hex 16` locally. |
| `PAYMENT_RAILS` | `["mock"]` | Default mock M-PESA rail. |

4. Deploy. The container runs `alembic upgrade head`, seeds the demo wallets if empty, and starts Uvicorn + the embedded outbox worker.
5. Note your Render URL, e.g. `https://tuza-pay-api.onrender.com`, and confirm `https://<render-url>/health` returns `{"status":"ok",...}`.

---

## 3. Create the static site on Render ($0)

1. In Render: **New → Static Site** → `benweru/tuza-pay`.
   - **Branch:** `main`
   - **Root Directory:** `web`
   - **Build Command:** `npm ci && npm run build`
   - **Publish Directory:** `out`
   - **Environment variable:** `NODE_VERSION` = `22`
2. After it deploys, open the static site in Render → **Redirects/Rewrites** → **Add Rule**:

| Source | Destination | Action |
| --- | --- | --- |
| `/api/*` | `https://tuza-pay-api.onrender.com/*` | **Rewrite** |

The action must be **Rewrite**, not Redirect. A rewrite keeps the API on the website's own address, so the session cookie stays first-party.

3. If the site's address is not `https://tuza-pay.onrender.com`, change `PUBLIC_BASE_URL` on the API service to `https://<your-site>.onrender.com/api`.

Both services deploy again whenever `main` changes.

---

## 4. Verify

1. Open `https://tuza-pay.onrender.com/api/health`. It should return `{"status":"ok",...}`. A 404 means the rewrite rule is missing.
2. Open <https://tuza-pay.onrender.com>. If the API was asleep, a note says the demo server is waking up; allow about a minute.
3. Click **Try demo as `@amina`** → check the balance, history, a mock M-PESA top-up, a send to `@baraka`, and a tip from the feed.
4. Open `/console/sign-in/` → sign in as `ops` / PIN `2580` → check that read-only console views load and money-moving actions are disabled.

---

## 5. Schedule the timed jobs ($0)

Render Free sleeps, so the API process cannot be trusted to run overnight work. GitHub Actions runs the same CLI jobs against Neon:

| When | Job | What it does |
| --- | --- | --- |
| Hourly, at :17 | `xmoney-resolve-topups` | STK Query and cash-out sweep for payments still waiting. |
| 03:00 Africa/Nairobi | `xmoney-recon`, then `xmoney-demo reset --yes` | Compares the day's ledger with the mock M-PESA's records and classifies breaks without repairing them. Then wipes visitor wallets and restores the seed. |

- **Why hourly:** each run keeps Neon awake for about 5 minutes, and Neon Free allows 100 CU-hours a month (about 400 hours at 0.25 CU). A run every 10 minutes would go over. The app also checks a waiting top-up whenever its owner views it.
- **Why the check comes first:** after the reset there is no visitor activity left to check. Results are kept for 30 days and listed in the staff console under **Recon** ([ADR 027](../adr/027-persistent-mock-payments.md)).
- GitHub pauses scheduled workflows in a public repo after 60 days without activity. Turn them back on from the **Actions** tab.

1. In the GitHub repo: **Settings → Secrets and variables → Actions → New repository secret**. Name: `FREE_DEMO_DATABASE_URL`. Secret: the same value as `DATABASE_URL` in Render (`tuza-pay-api` → **Environment**), starting with `postgresql+psycopg://`.
2. The workflow is [`.github/workflows/free-demo-jobs.yml`](../../.github/workflows/free-demo-jobs.yml). Until that secret exists, each run skips.
3. After Render has deployed `main`, open **Actions → Free demo jobs → Run workflow** and run `demo-reset` once. Top-ups made before ADR 027 are not in the mock's records, so skipping this makes the first check report them as missing.
4. Run `recon`. The log should end with `0 classified break(s)`.

The mock rail stays the default. Do not put Daraja secrets in this workflow.
