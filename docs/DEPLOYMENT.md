# Football Engine Lab — Beta Deployment Runbook

This runbook deploys the **Beta** release with:

- **Backend + PostgreSQL:** Render (`render.yaml` Docker Web Service + Managed PostgreSQL)
- **Frontend (`football-web`):** Vercel with `/api/*` reverse-proxy rewrites (same-origin `fq_session` cookies, zero cross-site cookie issues)
- **Billing:** Bachs **Live** mode (`sk_live_...`) with verified `X-Bachs-Signature-V2` webhooks
- **Auth:** Email/password accounts with HttpOnly cookie sessions (Google OAuth optional)

---

## Architecture Overview

```text
Browser
  │
  ▼  https://<your-app>.vercel.app
Vercel (football-web)
  ├─ /*          -> React SPA (index.html)
  └─ /api/*      -> Rewrite proxy -> https://<your-api>.onrender.com/api/*
                                         │
                                         ▼
                               Render (football-engine-api)
                                 ├─ FastAPI + Uvicorn (Docker)
                                 ├─ In-app background sync scheduler
                                 └─ Render Managed PostgreSQL (football-engine-db)

Bachs Live Webhooks
  └─ POST https://<your-api>.onrender.com/api/v1/webhooks/bachs
```

> **Why proxy `/api/*` through Vercel?**
> Browser calls stay on the same origin as your Vercel frontend, so `fq_session` works cleanly with `HttpOnly; Secure; SameSite=Lax` without Safari ITP / third-party cookie restrictions.
> Meanwhile, **Bachs webhooks** should point directly to your Render API URL (`https://<your-api>.onrender.com/api/v1/webhooks/bachs`) so raw request bytes arrive unmodified with no proxy timeout risk.

---

## Phase 0 — Local Docker Verification (Optional, Recommended)

Test the exact production container image locally against PostgreSQL 16 before pushing:

```bash
docker compose up --build
```

In a second terminal:

```bash
curl -fsS http://localhost:8000/api/v1/health
curl -fsS http://localhost:8000/api/v1/overview | head -c 400
```

Stop and clean up when done:

```bash
docker compose down -v
```

---

## Phase 1 — Deploy Backend & PostgreSQL on Render (Tagged Releases)

`render.yaml` sets `autoDeployTrigger: "off"` so normal commits to `dev`/`main` never trigger unexpected production deploys. Instead, pushing a version tag (`v*`, e.g. `v0.1.0-beta.1`) runs the release gate in [`.github/workflows/release-deploy.yml`](../.github/workflows/release-deploy.yml) and deploys that exact commit SHA to Render.

1. Push your branch to GitHub.
2. In the **Render Dashboard**, click **New → Blueprint** and select the `football-engine` repository (one-time provisioning).
3. Render reads [`render.yaml`](../render.yaml) and provisions:
   - **`football-engine-db`** — Managed PostgreSQL (`basic-256mb`)
   - **`football-engine-api`** — Docker Web Service (`starter`) with:
     - `autoDeployTrigger: "off"` (tag-driven releases only)
     - `healthCheckPath: /api/v1/health`
     - `preDeployCommand: alembic upgrade head && football-analytics bootstrap-data --only-if-empty`
     - Auto-generated `AUTH_SECRET_KEY` and `ADMIN_API_KEY`
     - `APP_ENV=production`, `AUTH_ENFORCED=true`, `AUTH_COOKIE_SECURE=true`, `AUTH_COOKIE_SAMESITE=lax`, `SHOW_INTERNAL_DETAILS=false`
4. Add two GitHub repository secrets (**GitHub → Settings → Secrets and variables → Actions**) for tag-based deploys:
   - `RENDER_API_KEY` — create in **Render Account Settings → API Keys**
   - `RENDER_SERVICE_ID` — copy `srv-...` from the `football-engine-api` URL in Render Dashboard
5. Cut and push a release tag whenever you want to deploy:
   ```bash
   git tag -a v0.1.0-beta.1 -m "Beta release v0.1.0-beta.1"
   git push origin v0.1.0-beta.1
   ```
   GitHub Actions runs tests/lint, triggers Render to deploy that exact tagged commit, and creates a GitHub Release (tags containing `-beta`/`-rc` are automatically marked as prereleases).
6. During Blueprint creation (or in **Service → Environment**), populate the `sync: false` environment variables:

| Variable | Value for Beta |
| --- | --- |
| `FRONTEND_URL` | Your Vercel production URL, e.g. `https://football-web.vercel.app` (or custom domain) |
| `CORS_ORIGINS` | Comma-separated frontend origins, e.g. `https://football-web.vercel.app` |
| `FOOTBALL_DATA_API_KEY` | Your `football-data.org` API token |
| `API_FOOTBALL_KEY` | Optional `api-football.com` fallback key |
| `BACHS_API_KEY` | Bachs **Live** secret key (`sk_live_...`) — see Phase 3 |
| `BACHS_PRO_PRODUCT_ID` | Bachs **Live** Monthly Pro product ID (`prod_...`) |
| `BACHS_PRO_YEARLY_PRODUCT_ID` | Bachs **Live** Yearly Pro product ID (`prod_...`) |
| `BACHS_WEBHOOK_SECRET` | Bachs **Live** webhook signing secret (`whsec_...`) |
| `BACHS_CHECKOUT_SUCCESS_URL` | `https://<your-vercel-domain>/account?billing=success` |
| `BACHS_CHECKOUT_CANCEL_URL` | `https://<your-vercel-domain>/account?billing=canceled` |
| `GOOGLE_CLIENT_ID` | Leave blank for email/password-only beta |
| `GOOGLE_CLIENT_SECRET` | Leave blank for email/password-only beta |
| `GOOGLE_REDIRECT_URI` | Leave blank (or `https://<your-vercel-domain>/api/v1/auth/google/callback` when enabling Google OAuth) |

5. Wait for the first deploy to finish. On first boot, `preDeployCommand` automatically runs Alembic migrations and seeds all bundled historical league CSVs from `src/data/raw` into PostgreSQL. Subsequent redeploys see existing rows and skip seeding in milliseconds.
6. Verify the live Render service:

```bash
curl -fsS https://<your-api>.onrender.com/api/v1/health
curl -fsS https://<your-api>.onrender.com/api/v1/overview
```

Confirm `"status": "ok"`, `"database": "connected"`, and non-zero `total_matches`.

---

## Phase 2 — Deploy Frontend (`football-web`) on Vercel with `/api/*` Proxy

1. `football-web/vercel.json` is already configured with the `/api/:path*` proxy rewrite, SPA fallback, `Cache-Control: private, no-store` on `/api/*`, and security headers. Verify the Render destination hostname in `football-web/vercel.json` matches your deployed Render URL (defaults to `https://football-engine-api.onrender.com`):

```json
{
  "rewrites": [
    {
      "source": "/api/:path*",
      "destination": "https://football-engine-api.onrender.com/api/:path*"
    },
    {
      "source": "/((?!api/).*)",
      "destination": "/index.html"
    }
  ]
}
```

2. In **Vercel Project Settings → Environment Variables**, ensure your frontend API base URL (e.g. `VITE_API_BASE_URL`) is **empty** (or `/api/v1` relative to the frontend origin) so browser requests hit `https://<your-app>.vercel.app/api/v1/...` instead of calling Render cross-origin.
3. Deploy `football-web` to Vercel and note its production URL (e.g. `https://football-web.vercel.app` or your custom domain).
4. Back in **Render → `football-engine-api` → Environment**, make sure `FRONTEND_URL`, `CORS_ORIGINS`, `BACHS_CHECKOUT_SUCCESS_URL`, and `BACHS_CHECKOUT_CANCEL_URL` match your final Vercel URL (no trailing slash on `FRONTEND_URL` or `CORS_ORIGINS`).

---

## Phase 3 — Bachs Live Mode Go-Live Checklist

Complete every item in the **Bachs Live Dashboard** before opening Beta signups:

1. **Switch to Live mode** in the Bachs Dashboard (confirm live account capabilities / card billing are active).
2. **Create Live recurring products:**
   - **Pro Monthly:** `USD 10.00`, recurring every `1 month` → set `BACHS_PRO_PRODUCT_ID` on Render.
   - **Pro Yearly:** `USD 100.00`, recurring every `1 year` → set `BACHS_PRO_YEARLY_PRODUCT_ID` on Render.
3. **Create a Live API Key (`sk_live_...`):**
   - Set `BACHS_API_KEY` on Render. Never commit it to Git or expose it to `football-web`.
4. **Configure the Live Webhook Endpoint:**
   - Endpoint URL: `https://<your-api>.onrender.com/api/v1/webhooks/bachs`
   - Subscribed events:
     - `customer.subscription.created`
     - `customer.subscription.updated`
     - `customer.subscription.deleted`
     - `invoice.paid`
     - `invoice.payment_failed`
   - Copy the generated Live signing secret (`whsec_...`) → set `BACHS_WEBHOOK_SECRET` on Render.
5. **Configure Public Checkout Redirect URLs** on Render:
   - `BACHS_CHECKOUT_SUCCESS_URL=https://<your-vercel-domain>/account?billing=success`
   - `BACHS_CHECKOUT_CANCEL_URL=https://<your-vercel-domain>/account?billing=canceled`
6. **Configure Bachs Customer Portal settings** in the Bachs Live Dashboard:
   - Enable payment method updates, subscription cancellation (end-of-period vs immediate), and plan switching if desired.
7. **Check Render startup logs** after redeploying:
   - Verify there are **no warnings** about `sk_sandbox_`, missing `BACHS_WEBHOOK_SECRET`, missing product IDs, or non-public redirect URLs.
   - Note: `APP_ENV=production` automatically refuses to boot if `AUTH_SECRET_KEY` is still the default dev value.

---

## Phase 4 — Trigger Initial Live Sync & Optional GitHub Actions Cron

`render.yaml` enables the in-app PostgreSQL-advisory-locked background scheduler (`AUTO_SYNC_ENABLED=true`, `AUTO_CSV_SYNC_ENABLED=true`). To pull the very latest fixtures immediately after first deploy:

```bash
curl -fsSL -X POST "https://<your-api>.onrender.com/api/v1/sync/csvs" \
  -H "Content-Type: application/json" \
  -H "X-Admin-Key: <ADMIN_API_KEY_FROM_RENDER>" \
  -d '{}'

curl -fsSL -X POST "https://<your-api>.onrender.com/api/v1/sync/all" \
  -H "Content-Type: application/json" \
  -H "X-Admin-Key: <ADMIN_API_KEY_FROM_RENDER>" \
  -d '{"provider": "auto"}'
```

If you also want redundant scheduled triggers via [`.github/workflows/scheduled-sync.yml`](../.github/workflows/scheduled-sync.yml), add two repository secrets in GitHub (**Settings → Secrets and variables → Actions**):
- `API_BASE_URL`: `https://<your-api>.onrender.com`
- `ADMIN_API_KEY`: the value generated by Render

---

## Phase 5 — Beta Smoke-Test Checklist

Run through each check against your live Vercel URL before inviting beta users:

- [ ] `GET /api/v1/health` returns `{"status": "ok", "database": "connected"}`
- [ ] `GET /api/v1/overview` returns populated historical matches and competitions
- [ ] `GET /docs` and `GET /openapi.json` return `404` (`SHOW_INTERNAL_DETAILS=false`)
- [ ] `POST /api/v1/sync/all` without `X-Admin-Key` returns `403`
- [ ] Register a new account via the Vercel UI → reload page → verify `GET /api/v1/auth/me` stays authenticated (confirms `fq_session` cookie works over HTTPS through Vercel `/api/*` rewrite)
- [ ] Run predictions/evaluations as a free user → confirm daily quota counts increment and return `402` (`QUOTA_EXCEEDED`) once exhausted
- [ ] Complete one real Bachs Live checkout flow → verify redirect back to `/account?billing=success`, `200` webhook delivery in Bachs Dashboard, and account tier upgrades to `pro`
- [ ] Open Bachs Customer Portal from `/account` → cancel the test subscription → verify `customer.subscription.updated` / `customer.subscription.deleted` syncs accurately in `/api/v1/billing/status`
