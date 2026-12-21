# Runbook: an STK top-up against the real Daraja sandbox

CI runs every top-up test against the local mock. This is the manual check that the same code works against Safaricom's **sandbox** (`sandbox.safaricom.co.ke`). The app refuses every other Safaricom host, so this cannot reach production.

## What you need

- A Daraja account at [developer.safaricom.co.ke](https://developer.safaricom.co.ke) with an app that has the **M-Pesa Express (Lipa Na M-Pesa Online)** sandbox product. The app page shows its **Consumer Key** and **Consumer Secret**.
- The sandbox **shortcode** and **passkey** from the portal's M-Pesa Express test credentials. The shortcode is usually `174379`.
- A phone on a Safaricom line you control. The sandbox sends a real STK prompt to it. Keep the amount at KES 1.
- Required: a public https tunnel to your machine, such as `cloudflared tunnel --url http://localhost:8000` (no account needed) or `ngrok http 8000`.

## Configure

Put the credentials in `api/.env`. That file is gitignored. Never commit it, and never paste the keys into an issue or PR.

```bash
# Offer both rails; the wallet app shows a switch, and the API defaults to the first.
PAYMENT_RAILS=["mock","sandbox"]
DARAJA_BASE_URL=https://sandbox.safaricom.co.ke
DARAJA_CONSUMER_KEY=<consumer key>
DARAJA_CONSUMER_SECRET=<consumer secret>
DARAJA_SHORTCODE=174379
DARAJA_PASSKEY=<passkey from the portal>
# Empty: any Safaricom number may be prompted. A non-empty list restricts the rail.
DARAJA_SANDBOX_ALLOWED_PHONES=[]

# The tunnel's https URL. Daraja will post to
# $PUBLIC_BASE_URL/v1/payments/stk/callback/$STK_CALLBACK_TOKEN
PUBLIC_BASE_URL=https://<your-tunnel-host>
STK_CALLBACK_TOKEN=<output of: python3 -c "import secrets; print(secrets.token_hex(16))">
# Required to be false whenever PUBLIC_BASE_URL is https, or startup refuses.
CONSOLE_MONEY_MOVING_ENABLED=false
```

Check before you run anything:

```bash
git status --short api/.env   # must print nothing: the file is ignored
```

## Run

Settings are read at startup and a quick tunnel gets a new URL each time, so start the tunnel and update `api/.env` before starting the API and worker:

```bash
make up && make migrate
cloudflared tunnel --url http://localhost:8000              # terminal 1; put its URL in api/.env
make run                                                    # terminal 2: the API, reading api/.env
make outbox-worker                                          # terminal 3: sends STK Push jobs
make smoke-topup PHONE=+2547XXXXXXXX RAIL=sandbox HANDLE=sandboxtest   # terminal 4
```

> Keep `mock` first in `PAYMENT_RAILS`. Tip payouts use the first rail, and a sandbox cash-out fails because B2C still uses the placeholder initiator and security credential.
> Keep the amount at KES 1. The worker retries timeouts and 5xx answers, so one top-up can prompt twice. If the handset is prompted again, stop `make outbox-worker`.
> Rollback: set `PAYMENT_RAILS=["mock"]` and restart both `make run` and `make outbox-worker`.

In the wallet app (`make run-web`), the top-up screen now has a **Mock / Daraja sandbox** switch. `make smoke-topup` registers `@sandboxtest` with that phone if it is new, signs in with the code from the sandbox inbox, starts a KES 1 STK Push, and polls `GET /v1/topups/{id}`. Approve the prompt on the phone. `None` in the initial `STK Push sent` line is normal until `make outbox-worker` sends the push. It prints each state and exits 0 only on `succeeded`:

```text
signed in as @sandboxtest
STK Push sent: None (initiated)
  pending
  succeeded
final: succeeded result_code=0 receipt=... wallet=KES 1.00
```

The callback usually lands in seconds; if it is lost, STK Query still decides the result.

## If it does not work

| Symptom | Likely cause |
| --- | --- |
| `Refusing to start: refusing Safaricom host` | `DARAJA_BASE_URL` is not exactly `https://sandbox.safaricom.co.ke`. |
| `Refusing to start: the sandbox rail needs DARAJA_CONSUMER_KEY…` | `PAYMENT_RAILS` includes `sandbox` but a key is still the `.env.example` placeholder or blank. |
| top-up refused with `rail_unavailable` | `PAYMENT_RAILS` does not include `sandbox`, or the allowlist is set and this phone is not on it. |
| top-up `failed` with "Invalid Access Token" or a 400 from OAuth | wrong consumer key or secret, or the app lacks the M-Pesa Express product |
| top-up `failed` with "Wrong credentials" | shortcode and passkey do not match |
| top-up `failed` with "Invalid CallBackURL" | `PUBLIC_BASE_URL` is not a public URL. Use the tunnel's https URL. |
| stays `initiated` | `make outbox-worker` is not running. |
| no prompt on the phone | the phone is not E.164 Safaricom (`+2547…` or `+2541…`), or the line is busy. Check the original top-up. Do not start another while it is `initiated` or `pending`. |
| stays `pending`, then `expired` | the prompt was ignored, or STK Query is rate limited. A late callback still credits the wallet. |
| result code `1032` / `1037` / `1` | cancelled on the phone / phone unreachable / insufficient funds |

Afterwards, `GET /v1/me/balance` (signed in) shows the credit, and `stk_callbacks` holds the raw callback. Record the date and the checkout id in the PR or release notes as evidence. Never record the credentials. Stop the tunnel when the test is done. Setting `PAYMENT_RAILS=["mock"]` does not close it, and it still exposes the local API.
