# Runbook: $0/month portfolio demo (Cloudflare Pages + Render + Neon)

The repo keeps its full AWS Terraform stack (`infra/terraform/`) as infrastructure-as-code evidence, but even an idle AWS deployment carries a ~$4–6/month floor (RDS disk, Secrets Manager, KMS), and an awake ALB + Fargate stack costs ~$40–57/month.

This runbook deploys the exact same application for **$0/month** with no credit card required:

- **Database:** Neon Free (PostgreSQL 16, auto-suspends after 5 minutes idle, wakes automatically in ~1s).
- **API + embedded outbox worker:** Render Free Web Service (builds `api/Dockerfile`, sleeps after 15 minutes idle, wakes in ~30–50s).
- **Frontend + `/api/*` proxy:** Cloudflare Pages (serves `web/out/` + `web/functions/api/[[path]].ts`, unlimited bandwidth, same-origin cookies).

---

## 1. Create the database on Neon ($0)

1. Sign in at [neon.tech](https://neon.tech) and create a project (region: **EU (Frankfurt)** or **EU (Ireland)**, PostgreSQL **16**).
2. Copy the **pooled or direct connection string** (either works; direct is simplest for Alembic).
3. Replace the `postgresql://` prefix with `postgresql+psycopg://` so SQLAlchemy uses `psycopg` v3:
   ```text
   postgresql+psycopg://<user>:<password>@<host>/<db>?sslmode=require
   ```
4. Keep this string for step 2. Do not commit it.

---

## 2. Create the API Web Service on Render ($0)

1. Sign in at [render.com](https://render.com) → **New → Web Service** → connect your GitHub repo (`benweru/xmoney-kenya`).
2. Configure the service:
   - **Branch:** `main`
   - **Root Directory:** `api`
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
| `TRUSTED_PROXY_HOPS` | `2` | Cloudflare Pages + Render proxy hops for rate limiting. |
| `PUBLIC_BASE_URL` | `https://<your-site>.pages.dev/api` | Set after step 3 (placeholder OK initially). |
| `DARAJA_MOCK_BASE_URL` | `http://127.0.0.1:10000/sandbox/daraja` | Render's default `PORT` is `10000`; mock calls itself inside the container. |
| `DARAJA_MOCK_CALLBACK_BASE_URL` | `http://127.0.0.1:10000` | Mock callbacks stay inside the container. |
| `STK_CALLBACK_TOKEN` | *(32 random hex chars)* | Run `openssl rand -hex 16` locally. |
| `PAYMENT_RAILS` | `["mock"]` | Default mock M-PESA rail. |

4. Deploy. The container runs `alembic upgrade head`, seeds the demo wallets if empty, and starts Uvicorn + the embedded outbox worker.
5. Note your Render URL, e.g. `https://xmoney-kenya-api.onrender.com`, and confirm `https://<render-url>/health` returns `{"status":"ok",...}`.

---

## 3. Deploy the frontend on Cloudflare Pages ($0)

1. Sign in at [dash.cloudflare.com](https://dash.cloudflare.com) → **Workers & Pages → Create → Pages → Connect to Git**.
2. Select `benweru/xmoney-kenya` and configure the build:
   - **Production branch:** `main`
   - **Root directory:** `web`
   - **Build command:** `npm run build`
   - **Build output directory:** `out`
3. Under **Settings → Environment Variables** (Production & Preview), add:
   - `API_ORIGIN` = `https://<your-render-service>.onrender.com` (no trailing slash).
4. Deploy. Cloudflare Pages serves `web/out/` from its edge and automatically activates `web/functions/api/[[path]].ts` to proxy `/api/*` to Render on the same origin.
5. Go back to Render and update `PUBLIC_BASE_URL` to `https://<your-site>.pages.dev/api`.

---

## 4. Verify

1. Open `https://<your-site>.pages.dev`.
   - The page loads immediately from Cloudflare's edge and pings `/api/health` in the background.
   - If Render was asleep, a calm status note (*"Waking up the free-tier demo server (~30–50s on first visit)..."*) appears until `/api/health` returns `200`.
2. Click **Try demo as `@amina`** → confirm the balance, history, mock M-PESA top-up, and P2P send to `@baraka` work.
3. Open `https://<your-site>.pages.dev/console/sign-in/` → sign in as `ops` / PIN `2580` → confirm read-only console views load and money-moving actions are disabled.
4. Paste your live `https://<your-site>.pages.dev` URL into [`README.md`](../../README.md).
