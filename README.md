# Company Research Agent

Enter a US ticker or company name and get a one-page investment brief in about a minute.
Every number is computed by code from cited sources (SEC EDGAR, market data, news), and
you can watch the agent work live in the browser.

**Status: Phase 2.** Web app with authentication, role-based authorization, per-user
Google sign-in, one free brief then Razorpay credit packs, live progress over SSE, and OpenAI as the default LLM.

## Run it locally (Windows + Docker Desktop)

### 1. Configure

```powershell
copy .env.example .env      # skip if .env already exists
```
Then edit `.env`:

| Setting | What to put |
|---|---|
| `OPENAI_API_KEY` | your OpenAI key |
| `SEC_USER_AGENT_EMAIL` | your email (SEC requires a contact) |
| `JWT_SECRET` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |

### 2. Start Postgres and the API

```powershell
docker compose up -d db
cd backend
.\.venv\Scripts\activate           # first time: py -3.11 -m venv .venv; pip install -e ".[dev]"
alembic upgrade head               # create / upgrade the schema
python -m app.cli create-admin --email you@example.com    # prompts for a password
uvicorn app.main:app --port 8000 --reload
```

### 3. Start the web app (second terminal)

```powershell
cd frontend
copy .env.example .env.local       # BACKEND_URL=http://localhost:8000
npm install
npm run dev
```

Open **http://localhost:3000**, sign in as the admin you created, and research a ticker.
Other people can create accounts at `/register`. Admins manage them at `/admin`.

**Everything in Docker instead:** `docker compose --profile full up -d --build`, then
`docker compose exec backend python -m app.cli create-admin --email you@example.com`.

**CLI (no web app):** `cd backend; python -m agent.run AAPL` streams progress in the terminal.

## Accounts, free brief and payments

- **Sign-up/sign-in is Google only** (verified Gmail by default, `GOOGLE_ALLOWED_DOMAINS`).
  One Google account = one user, keyed on Google's stable account id. Password login remains
  for admins created with `python -m app.cli create-admin`.
- **Credits:** every new account gets `FREE_RUNS` (1) brief, once, for life. Each brief uses one
  credit; failed or ambiguous runs are refunded. Admins are unlimited and can add credits from
  the Admin page. With no credits left the API returns `402` and the app shows the upgrade dialog.
- **Payments:** Razorpay Payment Links sell a one-time pack (`PLAN_CREDITS` for
  `PLAN_PRICE_MINOR` paise). Test mode is free and needs no KYC. Credits are granted when the
  user returns from Razorpay (the API re-fetches the link to check it is paid) and by the
  signed `payment_link.paid` webhook (`/api/razorpay/webhook` on the web app), which needs a
  public URL, so it is optional locally. Both are idempotent per payment link.
  Test payments: UPI ID `success@razorpay`, or a test card from Razorpay's docs.

## Deploy (free): Render + Neon

[render.yaml](render.yaml) defines both services on Render's free plan (region Singapore).
Postgres comes from [Neon](https://neon.tech)'s free tier. Free services sleep after 15 min idle.
They can't talk to each other privately, so the API has a public URL that only answers
requests carrying `INTERNAL_API_KEY`, which Render generates and shares with the web app.

1. Neon: create a project (region AWS Singapore) and copy the **direct** connection string.
2. Render: New > Blueprint > this repo. Fill in the prompted values (`DATABASE_URL`, keys,
   `APP_URL` = the web app's URL, `BACKEND_URL` = the API's URL; fix them after the first deploy
   if Render picked different names).
3. Google Cloud Console: add `{APP_URL}/api/auth/google/callback` as a redirect URI and publish
   the OAuth consent screen (otherwise only listed test users can sign in).
4. Admin account (Render's free plan has no shell): run locally against Neon:
   `DATABASE_URL=<neon url> python -m app.cli create-admin --email you@example.com`.

## Architecture

```
Browser ──► Next.js (BFF) ──Bearer JWT──► FastAPI ──► LangGraph agent ──► SEC / prices / news / OpenAI
   ▲          httpOnly cookies              │                 │
   └──SSE─────(streams progress)◄───────────┘           Postgres: users, refresh tokens,
                                                         runs, tool cache (Alembic)
```

### Authentication
- **Passwords** are hashed with argon2id. Login failures are rate-limited per (email, IP)
  and per email, and an unknown email gets the same error as a wrong password.
- **Access token:** a JWT (HS256, algorithm pinned, issuer checked) that expires after
  15 minutes.
- **Refresh token:** opaque, stored as a SHA-256 hash, valid for 7 days, and **rotated on
  every use**. Replaying a rotated token revokes the whole session family (a theft signal),
  except within a 30-second grace window that covers parallel requests from the same browser.
- **The browser never holds a token.** The Next.js server keeps both in `httpOnly`,
  `SameSite=Lax` cookies and adds the Bearer header when it proxies `/api/backend/*` to
  FastAPI. The proxy only allows specific paths, so the token endpoints can't be reached
  through it. State-changing requests must pass a same-origin check.
- Security headers include a CSP, `X-Frame-Options: DENY` and HSTS (in production).

### Authorization
- **Roles:** `user` and `admin`. Every request loads the user from the database, so
  disabling an account or changing a role takes effect on the next request. The role in
  the JWT is never trusted.
- **Briefs are private to their owner.** Requests for someone else's brief get a 404, not
  a 403, so brief IDs can't be probed. Admins can see all briefs.
- **Admins** can change roles, disable accounts (which also revokes the user's sessions),
  add or remove a user's briefs (credits), and see spend per user. Admins can't demote or disable
  themselves.
- **Cost controls:** lifetime credits (one free brief, then paid packs; admins
  unlimited), a per-run hard budget in USD and tokens, and `MAX_CONCURRENT_RUNS`.
- Route gating in Next.js `proxy.ts` only improves the UX. The backend enforces every rule.

### Agent
```
resolve_company → plan → ┬ fetch_financials   (SEC XBRL + price)  ┐
                         ├ fetch_filings_text (latest 10-K text)   ├→ analyze → write_brief
                         ├ fetch_news         (Tavily → DDG)       │
                         └ fetch_peers        (same-SIC peers)     ┘
```
- **The LLM never produces numbers.** pandas computes them. Tables and sources are
  rendered by code. The writer may only quote pre-formatted, cited facts.
- **Every tool call** has a timeout, retries with backoff, a fallback provider where one
  exists, and a Postgres cache.
- **A failed source degrades its section** instead of failing the whole brief.
- **Runs** execute in the API process (bounded by a semaphore). Their events are buffered
  so a late or reconnecting browser replays everything so far, then follows live.
  To scale out, move execution to a worker queue and the event bus to Redis; the HTTP
  contract stays the same.

### LLM configuration (`.env`)
| Role | Default | Used for |
|---|---|---|
| `LLM_FAST_*` | `openai` / `gpt-4.1-mini` | peer shortlist, news queries |
| `LLM_STRONG_*` | `openai` / `gpt-4.1` | writing the prose sections |

Providers: `openai`, `google_genai`, `groq`, `ollama`. A typical brief costs a few cents.
Each brief page and the admin console show the exact cost.

## Tests

```powershell
cd backend;  pytest -q; ruff check .
cd frontend; npx tsc --noEmit; npm run lint; npm run build
```
Backend tests cover the tools (mocked HTTP), analysis math, budget, the graph (fake LLM),
and the API: login, rate limiting, token rotation and reuse detection, forged tokens,
role changes, account disabling, owner-only access, credits and refunds, Google sign-in rules, Razorpay
fulfilment (signed webhook, idempotency), and a full run over SSE.

## Known limitations
- Valuation uses the latest **fiscal-year** EPS and revenue, not trailing-twelve-months.
- Peers come from the same SIC code only.
- No verify/fix pass yet. Numbers in the prose are constrained to cited facts by prompt,
  not checked by code.
- The login rate limiter and the run event bus are in-process: fine for one API instance.
