# Project Overview — Expense Tracker & Wedding Planner

## What This App Is

A personal finance + wedding planning web application built for two specific users: **Yosef** and **Karina**. The UI is in Hebrew; the code, identifiers, and API surface are in English.

It is deployed on **Railway** as a Docker container and is a server-rendered monolith. There is no client-side framework and no JS build step.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12 |
| Web framework | FastAPI 0.136.3 + Uvicorn 0.29.0 |
| Middleware/sessions | Starlette 1.7.0 |
| Database | SQLite (raw `sqlite3`, no ORM) |
| Schema validation | Pydantic v2 |
| Templating | Jinja2 3.1.6 (server-side rendered) |
| Background jobs | APScheduler 3.10.4 |
| Excel export | OpenPyXL 3.1.5 |
| Investments engine (נטו) | pandas 3.1.2, numpy 2.5.5, yfinance 1.8.0, pypdf 7.3.1 — imported lazily, never at app start |
| Auth cookies | itsdangerous (signed cookies) |
| Frontend JS | Vanilla JS, no bundler, no framework |
| Charts | Chart.js (vendor-bundled) |
| CSS | Single `main.css` |
| PWA | Service worker at `/sw.js`; icons + `manifest.json` under `static/` (`layout/_icons.html`) |

---

## Project Structure

```
expense_tracker/
├── app/
│   ├── backend/
│   │   ├── app/
│   │   │   ├── main.py              # App factory, middleware, routers, lifecycle
│   │   │   ├── db/                  # Schema, migrations, DB connection helpers
│   │   │   │   ├── __init__.py      # Connection helpers + initialise_database() (calls each ensure_schema in order)
│   │   │   │   ├── finance.py       # Core tables, finance migrations, default data
│   │   │   │   ├── wedding.py       # Wedding tables, migrations, default rooms + milestones
│   │   │   │   ├── renovation.py    # Renovation tables, migrations, starter rooms
│   │   │   │   ├── workouts.py      # Arena tables: workouts, spanish_reviews, push_subscriptions
│   │   │   │   └── wealth.py        # נטו: wealth_portfolios, wealth_transactions (ledger), wealth_prices
│   │   │   ├── auth.py              # @public decorator, route matcher builder
│   │   │   ├── recurrence.py        # Recurring transaction materialization engine
│   │   │   ├── seed_data.py         # Legacy seed helpers
│   │   │   ├── templating.py        # The one Jinja2Templates + template/static paths + wedding_header global
│   │   │   ├── api/                 # JSON REST endpoints
│   │   │   │   ├── transactions.py  # CRUD + export
│   │   │   │   ├── recurrences.py   # CRUD + apply-once
│   │   │   │   ├── statistics.py    # Aggregated stats
│   │   │   │   ├── backup.py        # ZIP + Excel backup
│   │   │   │   ├── wedding/         # Wedding API: package, one module per feature, `__init__` aggregates the routers
│   │   │   │   ├── workouts.py      # Workouts admin CRUD (sessions + imported stations)
│   │   │   │   ├── push.py          # קריאה לזירה: Web Push subscribe/unsubscribe/test
│   │   │   │   ├── wealth.py        # נטו: /api/wealth (Yosef only; /shadow/* also take the WEALTH_API_TOKEN bearer)
│   │   │   │   ├── shortcut.py      # בלי לפתוח: /api/shortcut (iPhone Shortcut, token in the path) + rotate
│   │   │   │   └── today.py         # /api/today aggregate + /api/quick-add/options
│   │   │   ├── routes/              # HTML page routes (Jinja2 rendering)
│   │   │   │   ├── auth.py          # /login, /logout + the login rate limit
│   │   │   │   ├── home.py          # / (היום), /more, /more/shortcut, /sw.js
│   │   │   │   ├── finances.py      # /finances/* pages + recurrence inline forms
│   │   │   │   ├── wedding.py       # /wedding/* pages + public /invite RSVP pages
│   │   │   │   ├── partials.py      # HTMX-style partial HTML fragments
│   │   │   │   ├── workouts.py      # Workouts page + admin page
│   │   │   │   ├── wealth.py        # /wealth (נטו) page shell
│   │   │   │   └── debug_logs.py    # Debug log viewer
│   │   │   ├── schemas/             # Pydantic models
│   │   │   │   ├── transactions.py
│   │   │   │   ├── recurrences.py
│   │   │   │   ├── backup.py
│   │   │   │   └── workouts.py
│   │   │   └── services/
│   │   │       ├── auth_middleware.py     # AuthMiddleware class
│   │   │       ├── backup_service.py     # ZIP/Excel backup implementation
│   │   │       ├── cache_service.py      # In-memory stats cache
│   │   │       ├── fixed_income.py       # הכנסות קבועות: create from a past date, raise, stop/resume, delete
│   │   │       ├── flow.py               # כספים בדפדוף: the /finances/flow payload + the monthly goal
│   │   │       ├── hebrew_dates.py       # Hebrew relative-date labels (באיחור ביומיים, בעוד 4 ימים)
│   │   │       ├── people.py             # Household users (Yosef/Karina) with display names + colors
│   │   │       ├── quick_add.py          # Categories/accounts in the person's own order (quick-add sheet + shortcut)
│   │   │       ├── shortcut_link.py      # The shortcut's personal link: derive / verify / rotate / restore the token
│   │   │       ├── today.py              # היום queue: urgent tasks across modules + month totals
│   │   │       ├── wedding_plan.py       # Countdown, date-anchored milestones, headcount, committed money
│   │   │       ├── cron_service.py       # APScheduler background jobs
│   │   │       ├── push_service.py       # Arena Web Push: VAPID config, subscriptions, morning/evening texts
│   │   │       ├── workouts/             # Workouts arena logic (no re-exports in __init__.py)
│   │   │       │   ├── catalog.py        # Static game content: paths/stations, exercises, tempos, warm-ups, cues
│   │   │       │   ├── holo.py           # exercises.glb reader: clip names, front-view clips, clip bounds
│   │   │       │   ├── progress.py       # Derived from saved rows: XP, levels, ranks, streaks, paths, plan, boss
│   │   │       │   ├── legacy.py         # Old browser-only "כבשתי!" flags import
│   │   │       │   └── admin.py          # Back-office grouping of rows into sessions
│   │   │       ├── wealth/               # נטו engine (pandas): import only inside handlers / jobs, no re-exports
│   │   │       │   ├── config.py         # Enums, cost / tax / provident-fee models, tickers (no pandas)
│   │   │       │   ├── ledger.py         # Txn row shape, cash semantics, load/insert the ledger
│   │   │       │   ├── market.py         # wealth_prices cache, yfinance refresh (lazy), refresh_all
│   │   │       │   ├── tax.py            # FIFO lots, real (index-adjusted) gain, unrealized liability
│   │   │       │   ├── valuation.py      # Daily replay of a ledger in ILS/USD under each truth mode
│   │   │       │   ├── performance.py    # TWR, XIRR (bisection), CAGR, Sharpe, drawdown, alpha
│   │   │       │   ├── broker.py         # PaperAccount: intents → ledger rows with every cost applied
│   │   │       │   ├── analytics.py      # Read side: timeseries, leaderboard, holdings
│   │   │       │   ├── shadow.py         # ShadowBroker: paper-trading SDK for strategy code (conn required)
│   │   │       │   ├── importers.py      # IBI export + provident statements → ledger rows
│   │   │       │   └── statement.py      # IBI monthly PDF (pypdf): parse, open or reconcile to its total
│   │   │       ├── logging_service.py    # configure_logging(), print redirect
│   │   │       └── production_logging.py # Railway-specific logging
│   │   ├── backups/                 # ZIP and Excel backup files
│   │   └── data/budget.db           # SQLite database
│   └── frontend/
│       ├── templates/
│       │   ├── finances/            # base.html, index, transactions, statistics, backup
│       │   ├── wedding/             # 15 wedding feature templates
│       │   ├── pages/               # login.html
│       │   ├── layout/              # Shared layout fragments (_icons.html = favicon / home-screen icon links)
│       │   └── partials/            # Reusable partial HTML
│       └── static/
│           ├── css/main.css         # (+ workout.css, renovation.css, wealth.css, flow.css: one page each; quick-add.css: the sheet)
│           ├── icons/               # App icon: icon.svg (source) + PNGs rendered from it
│           ├── manifest.json        # Web app manifest (name, icons, colors)
│           └── js/
│               ├── charts/          # donut.js, monthly.js, helpers.js
│               ├── components/      # form-manager.js
│               ├── core/            # animations.js
│               ├── pages/           # one file per page: <module>-<page>.js (נטו: wealth-terminal.js)
│               ├── vendor/          # Chart.js and other third-party libs
│               ├── sw.js            # Service worker (PWA)
│               └── workout.js
├── tests/
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── .env
```

---

## Application Modules

### 1. Finance Module
- Track income and expense transactions by date, amount, category, user, and account
- Monthly budget view with category drilldowns
- Statistics with charts (Chart.js: donut and monthly bar)
- Recurring (subscription) expense management
- הכנסות קבועות (`/finances/income`, `services/fixed_income.py`): the income form with a frequency saves a `recurrences`
  row in an income category, starting on any date; past periods are booked at once. Periods that already have a
  hand-typed income (same person + category; same month, or same day for weekly) are skipped unless unticked. A raise
  applies from a date (hand-corrected rows keep their amount), stop/resume never fills the gap, delete also removes
  what was booked. The recurring *expense* pages and totals leave these rules out (`fixed_income.IS_EXPENSE_SQL`).
- כספים בדפדוף (`/finances/flow`, `services/flow.py`, `static/js/pages/finances-flow.js`, `static/css/flow.css`): the
  phone's מגמות tab, a standalone full-screen page (no `layout/base.html`, no Tailwind). Sideways (native scroll-snap)
  changes the page: היעד, לאן הלך, מי שילם, השנה, מה מגיע; dragging up / down changes the month on all of them. Every
  picture is drawn from one fractional month `m`, so it follows the finger. Up to 12 months ending now, all derived;
  only the goal is stored (`system_settings.monthly_expense_goal`, default 18,000, `PUT /api/statistics/goal`, edited
  by tapping the goal line). The "+" in its bottom bar is the same quick-add sheet as the tab bar's; after an
  expense the page reloads in place (`quick-add:saved` event). `/finances/statistics` stays as the detailed page (desktop, and a link from השנה).
- Excel export and ZIP database backups
- בלי לפתוח (`/more/shortcut`, Yosef and Karina only): an iPhone Shortcut adds an expense without opening the app.
  Each person gets two personal links, `/api/shortcut/{token}/categories` (JSON list of `"{emoji} {name}"` in the
  quick-add order, no income) and `/api/shortcut/{token}/expense` (POST `amount`, `category?`, `note?`; dated today,
  payer = the link's owner, account = their default). Both are `@public`; the token in the path is the login and every
  answer, errors included, is plain Hebrew text for the phone's notification. The token is derived, never stored:
  `URLSafeSerializer(SESSION_SECRET_KEY, salt="shortcut-link")` over `{"u", "v"}`; `POST /api/shortcut/rotate` bumps
  `v` (old links die at once) and `{"restore": n}` undoes that once. A `uvicorn.access` filter masks the token in logs.

### 2. Wedding Module
A full second sub-app inside the same codebase:
- Vendor management (quotes, deposits, files, contact info, status)
- Guest management with RSVP, dietary preferences, plus-ones, children, overnight stay
- Seating plan (drag-and-drop table layout)
- Lodging and room assignments for overnight guests
- Wedding task list
- Wedding budget tracker
- Notes, ideas, timeline events
- RSVP invite links (token-based, public routes)

### 3. Workouts Module
Calisthenics tracker built as a game ("הזירה"): `pages/workout.html` + `static/js/workout.js` + `static/css/workout.css`.
- Views on one page, switched by hash: `#home` (today's mission per quest path), `#map`, `#profile`, `#history`.
- A workout runs in a full-screen arena (warm-up → ready → set → rest → reward), one set at a time; after the
  warm-up the training waits on a "ready" screen until the athlete presses start. The session resumes
  from `localStorage` (`workout_active_session_v2`) after a refresh.
- XP, levels, ranks, streaks and achievements are derived from history in `services/workouts/progress.py` — never stored.
- Quest paths = `SKILL_PROGRESSIONS`; a station is conquered by 5 workouts in its rep range (counted, no button).
  Each station carries its `unit` (`reps`, or `sec` for a static hold — the UI labels the target accordingly),
  one `how` line and its own two form cues. A `prep=True` station (entry step, e.g. negative pull-ups) also
  counts as conquered once the station after it is, so adding one never sends anyone back. A saved row is matched back to its station **by name**
  (`STATION_INDEX` / `STATION_RENAMES`), so re-ordering a path never re-credits old history; the imported
  legacy flags stay numbered in `LEGACY_STATION_ORDER` and are translated on read.
  `POST /workouts/legacy-progress` imports the old browser-only "כבשתי!" flags once (kept in `system_settings`).
- Exercise hologram: `static/holo/exercises.glb`, one animation clip per exercise (`holo_key()`),
  shown with `<model-viewer>` from jsDelivr. No file → the plain arena. The shipped model is
  generated by `python3 tools/build_exercises_glb.py` (stdlib only; `--preview` for a stick sheet,
  `--render` for a shaded look through the arena's own cameras). Each clip carries the prop its
  grip implies (bar / parallettes / pole), and the model's glTF `extras.front_view_clips` names
  the clips the arena should open on the front camera. See `static/holo/README.md`.
- Admin screen: `/workouts/admin` (`pages/workout_admin.html`) — the back office for the saved rows.
  Lists every session of the selected household member, and adds / edits / deletes them through
  `api/workouts.py`. A **session** is the group of rows sharing
  `(user_id, date, workout_type, total_duration)` — the same grouping the history uses — so any of
  its row ids addresses it. It also clears the stations imported from the old browser-only flags.
  Everything derived (XP, levels, streaks, conquered stations) follows from these rows, so an edit
  here moves the game state with it. Reachable from the history view and from `/more`.

### 4. Wealth Module (נטו) — Yosef only
Yosef's investments — the IBI self-directed account, the Harel provident fund and paper-traded strategy
models — valued after fees, tax and the dollar, next to the S&P 500. Page `/wealth`: `pages/wealth.html` +
`static/js/pages/wealth-terminal.js` (vanilla JS + the vendored Chart.js) + `static/css/wealth.css` (its own
dark ink look, every rule under `.wealth`; the template links it, like `workout.css`). Boot data in
`<script type="application/json" id="wealth-data">` = `{"has_portfolios", "has_fx"}`; everything else comes
from `/api/wealth`. Linked from `/more` and the desktop navbar/footer, for Yosef only.
- The page: control bar (currency / truth mode / range, kept in `localStorage` `wealth_view_v1`) → truth strip
  (ברוטו ← אחרי עמלות ← אחרי עמלות ומס) → Chart.js growth chart with toggle pills → sortable risk-and-cost table
  → "בתוך התיק" (holdings, costs, delete with a 6 s `AppToast` undo) beside the what-if blend (computed in the
  browser from `daily_return`) → adding data (IBI monthly PDF, IBI CSV/Excel, provident form/file, paper model, price refresh; after
  any write the page asks `/market/refresh` itself, best effort).
- IBI's monthly PDF statement (`POST /api/wealth/import/ibi-statement`, `services/wealth/statement.py`): the
  statement is the truth **on its own date** (השלמת עבר). The route takes several files at once (field `file`
  repeated), imports them oldest first, each in its own transaction, and reports `statements` + `failed`. A
  *closing row* = BUY/SELL/DEPOSIT/WITHDRAWAL stamped at exactly 12:00 (DIVIDEND/FEE rows are never deleted);
  closing rows already on the statement's day are replaced (`refreshed`), then it is placed (`placement`):
  `opening` (empty ledger) / `start` (only later rows) open the portfolio — a deposit of the total, a BUY per
  security at the statement price with the statement's cost in `basis_ils`, movement lines ignored; `between` /
  `latest` add the month's dividends (with both tax lines) and the account fee not already there, then close the
  books on the statement's total — a position change becomes a BUY/SELL at the statement price, a cash gap a
  DEPOSIT/WITHDRAWAL — returned as `estimated`. With later rows, the next statement day N is re-closed
  (`reclosed`): its closing rows are rewritten so positions and cash after N do not move (a re-closed BUY keeps
  the deleted row's `basis_ils` pro rata). Later rows but no later statement day (only CSV trades) = 422, nothing
  written. Any order of uploads gives the same books. pypdf gives Hebrew in visual order, so keywords are matched
  both ways. Every statement upserts its prices and USD rate into `wealth_prices`. No real statement is ever
  committed; tests use invented numbers.
- Costs: `CostModel.fx_spread_pct` = 0.7% (IBI's conversion fee under $15,000). `market.refresh` survives a ticker
  Yahoo does not know (0 rows for it) and only fails when nothing at all could be fetched.
- First run: an IBI import fetches `USDILS=X` back to the file's earliest date (`importers.ensure_fx_cover`;
  502 when that fails and the file has no fx column). With no USD/ILS cached at all, an all-shekel portfolio
  (a provident fund) is valued on a flat 1.0 rate, holdings report `fx: null`, and the dollar view answers 400
  (the page disables "$ דולר" until a refresh brings a rate).
- One event-sourced ledger (`wealth_transactions`) for every portfolio kind (`REAL` / `PROVIDENT` / `SHADOW`).
  Values, returns (TWR), XIRR, FIFO lots, tax liability and fees are replayed from it on every request —
  nothing derived is stored. Three truth modes: `GROSS`, `NET_FEES`, `NET_TAX`; currency `ILS` / `USD`.
- The engine is `services/wealth/` (ported from the standalone wealth-terminal project). It imports
  pandas/numpy, so `api/wealth.py`, `routes/wealth.py` and `cron_service` import it **inside** handlers/jobs;
  `import app.backend.app.main` must never load pandas (a test checks it in a subprocess).
- No CPI table: the engine gets `cpi=None`, so ILS-quoted assets are taxed on the nominal gain
  (USD assets are indexed to USD/ILS). XIRR uses a plain bisection (no scipy).
- Prices: `wealth_prices` caches Yahoo closes (via yfinance, lazily imported), `USDILS=X` and the provident
  fund's implied NAV. Refreshed by `POST /api/wealth/market/refresh` and nightly at 23:30 Asia/Jerusalem.
- Paper models: `ShadowBroker(portfolio_id, conn=conn)` pays exactly the commission, FX spread, slippage
  and tax a real order would. Strategy scripts reach the same thing over `/api/wealth/shadow/*` with
  `Authorization: Bearer <WEALTH_API_TOKEN>`.
- No demo data in the app; `tests/wealth_seed.py` builds a synthetic market for the tests only.

---

## Database Schema

All tables in a single SQLite file at `app/backend/data/budget.db`. Connection uses `row_factory = sqlite3.Row` and `PRAGMA foreign_keys = ON`.

**Finance tables:**
- `categories` — `id, name (UNIQUE), is_saving (bool)`. Seeded with Hebrew names: משכורת, קליניקה, בריאות, חסכונות (is_saving=1), פנאי, הוצאות בית, רכב, תחבורה, אוכל בחוץ.
- `users` — `id, name (UNIQUE)`. Seeded with `Yosef` and `Karina` (migrated from Hebrew names).
- `accounts` — `id, name (UNIQUE)`. Seeded with מזומן (cash) and כרטיס אשראי (credit card).
- `transactions` — `id, date, amount, category_id (FK), user_id (FK), account_id (FK nullable), notes, tags, recurrence_id (FK nullable), period_key`. UNIQUE on `(recurrence_id, period_key)` for idempotency.
- `recurrences` — `id, name, amount, category_id (FK), user_id (FK), frequency (monthly/weekly/yearly), day_of_month, weekday, next_charge_date, active (bool), account_id (nullable FK)`.
- `recurrence_skips` — `(recurrence_id, period_key)` PK. Tracks skipped occurrences.
- `system_settings` — `key (PK), value, updated_at`. Key/value metadata store. `shortcut_link_version:<USERNAME>` = the version of that person's shortcut link (absent = 1). `monthly_expense_goal` = the goal of /finances/flow (absent = 18000).

**Wedding tables:**
- `wedding_vendors`, `vendor_quote_items`, `vendor_files`
- `wedding_guests`, `wedding_tasks`, `wedding_budget_items`, `wedding_settings`
- `wedding_notes`, `wedding_ideas`, `wedding_timeline_events`
- `wedding_seating_tables`, `wedding_seating_assignments`
- `wedding_rooms`, `wedding_room_assignments`
- `wedding_milestones` — `id, title, offset_days, kind, completed, custom_date, sort_order`. Dates are always computed as `wedding_date + offset_days` (so changing the wedding date moves them) unless `custom_date` pins one. 12 defaults are seeded once, the first time a wedding date exists (flag `wedding_milestones_seeded` in `system_settings`).
- `wedding_tasks.owner` — nullable `users.name` of the household member who took the task (same list as the finances payer).
- `wedding_vendors.portions_ordered` — meals booked with the catering vendor; `wedding_settings.venue_capacity` — seats at the venue.

**Workouts table:**
- `workouts` — `id, user_id (FK), date, workout_type, total_duration, exercise_name, total_sets, total_reps, skill_key, stage_index, max_reps`. One row per exercise per session. `skill_key`/`stage_index` = the quest station trained (older rows are matched by their `"hebrew (English)"` name); `max_reps` = best single set, for personal records.
- `push_subscriptions` — `id, user_id (FK, cascade), endpoint (UNIQUE), p256dh, auth, created_at`. One Web Push subscription per device; subscribing an existing endpoint re-points it to the current user. Push texts are never stored; `system_settings` key `push_sent:<morning|evening>:<YYYY-MM-DD>` marks a daily run as done.

**Wealth tables (נטו):**
- `wealth_portfolios` — `id TEXT PK, name, portfolio_type ('REAL'|'PROVIDENT'|'SHADOW'), description`.
- `wealth_transactions` — the ledger: `id, timestamp, portfolio_id (FK), portfolio_type, asset_ticker, action (BUY/SELL/DEPOSIT/WITHDRAWAL/FEE/DIVIDEND), quantity, price_native, currency (USD/ILS), fx_rate_usd_ils, commission_ils, tax_withheld_ils, basis_ils`; `basis_ils` (nullable, inline migration) is the tax cost of a BUY when it is not what was paid — only opening positions from an IBI statement carry it, and only tax lots read it; index on `(portfolio_id, timestamp)`. Quantities and prices are non-negative — the action carries the sign. FEE rows name their friction in `asset_ticker` (`FX_SPREAD`, `SLIPPAGE`, `MGMT_FEE`, `DEPOSIT_FEE`).
- `wealth_prices` — `ticker, date, close`, PK `(ticker, date)`: Yahoo cache, `USDILS=X`, implied fund NAVs.

**Migrations** are inline in each module's `ensure_schema(conn)` under `app/backend/app/db/` (called in order by `initialise_database()`: finance → wedding → renovation → workouts → wealth), using `PRAGMA table_info()` to detect and add missing columns. No migration framework is used.

---

## Authentication

**No user table with hashed passwords.** Credentials come entirely from environment variables: `USER_PASSWORD_<USERNAME>` for each name in `ALL_USERNAMES` (`services/access.py`). Username match is case-insensitive.

**Per-user module access** lives in `services/access.py` and is enforced by `AuthMiddleware` (`can_access_path`) — a blocked GET is redirected to `home_path_for(user)`, a blocked API call gets 403:
- `YOSEF` — everything. `KARINA` — everything except renovation and wealth.
- Wealth (`/wealth`, `/api/wealth`) is `WEALTH_USERS = {YOSEF}` only — checked before the "unknown username = full access" fallthrough, so nobody else reaches it. A blocked `/api/wealth` call gets 403 even for a GET. The three `/api/wealth/shadow/*` POST routes are `@public` and check for themselves: a valid `WEALTH_API_TOKEN` bearer, or a Yosef session/cookie (`auth_middleware.request_user`).
- `TSAHALA` — renovation only; `YONATAN` — workouts only (`MODULE_ONLY_USERS`: prefixes + landing page). Yonatan has his own `users` row (seeded in `db/finance.py`) for `workouts.user_id`, but `people.household()` stays Yosef/Karina so he never appears as a finances payer or wedding task owner. In the workouts back office (`/workouts/admin`, `/api/workouts`) he only sees and edits his own sessions (`people.workout_people`); the household manages everyone who trains.
- `layout/base.html` hides the tab bar and the other modules' links for single-module logins.

**Session-based auth:**
1. On login (`POST /login`), credentials are checked against env vars
2. On success: `request.session["user"] = {"username": user_key}` is set
3. A signed fallback cookie `auth_user` is also set using `itsdangerous.URLSafeSerializer(SESSION_SECRET_KEY, salt="auth-user")`
4. `AuthMiddleware` (Starlette `BaseHTTPMiddleware`) checks session first, falls back to cookie
5. Unauthenticated requests → 302 redirect to `/login`

**Public routes** are decorated with `@public` (from `auth.py`). `build_public_route_matchers()` scans all registered routes at startup and passes regex+methods tuples to `AuthMiddleware`.

**Rate limiting:** IP-based in-memory counter in `routes/auth.py`. No external store.

**Session config:**
- `SESSION_SECRET_KEY` is required — missing key = startup crash (by design)
- 24-hour max_age
- Production (Railway): `SameSite=None; Secure=True`
- Development: `SameSite=lax; Secure=False`

---

## Recurring Transactions Engine

Lives in `recurrence.py`. Uses a **catch-up / materialization** model — not real-time.

- `apply_recurring(today=None)` iterates all active recurrences where `next_charge_date IS NOT NULL`
- For each: loops `while next_charge_date <= today`, inserting a transaction per due period
- Each insert is idempotent via `UNIQUE(recurrence_id, period_key)` constraint
- Checks `recurrence_skips` before inserting
- Advances `next_charge_date` by one interval after each insert
- Amounts are stored as negative (`-abs(amount)`), except in an income category: positive, with the rule's name as `notes`
- Frequency advances: monthly = +1 month preserving day (clamped to last day); weekly = +7 days; yearly = +1 year

**Triggered by:**
1. App startup (immediately via `CronService`)
2. Daily cron at 03:15 server time (Asia/Jerusalem)
3. `POST /api/system/apply-recurring`
4. After creating a new recurrence via `POST /api/recurrences`

---

## API Routes

| Router | Prefix | Description |
|---|---|---|
| `pages_router` | (no prefix) | HTML page views (Jinja2) |
| `partials_router` | `/partials` | Partial HTML fragments |
| `transactions_api` | `/api/transactions` | CRUD + Excel export |
| `recurrences_api` | `/api/recurrences` | CRUD + apply-once, `GET /income-preview` |
| `system_api` | `/api/system` | `POST /apply-recurring` |
| `statistics_api` | `/api/statistics` | Aggregated stats + cache clear, `PUT /goal` (monthly expense goal) |
| `backup_api` | `/api/backup` | ZIP + Excel backups |
| `wedding_api` | `/api/wedding` | Full wedding module CRUD |
| `workouts_router` | (no prefix) | Workouts page, admin page + data |
| `workouts_api` | `/api/workouts` | Admin CRUD: sessions + imported stations |
| `push_api` | `/api/workouts/push` | `GET /key`, `POST`/`DELETE /subscribe`, `POST /test` (arena Web Push) |
| `debug_logs_router` | (no prefix) | Debug log viewer |
| `today_api` | `/api` | `GET /today` (היום aggregate), `GET /quick-add/options` |
| `shortcut_api` | `/api/shortcut` | `GET /{token}/categories`, `POST /{token}/expense` (`@public`, token = login, plain-text answers); `POST /rotate` (session, household only) |
| `wealth_router` | (no prefix) | `GET /wealth` (נטו page shell) |
| `wealth_api` | `/api/wealth` | `GET /portfolios`, `/timeseries`, `/leaderboard` (`mode`, `currency`, `start`, `end`), `/portfolios/{id}/holdings`, `/portfolios/{id}/transactions`; `DELETE /portfolios/{id}`; `POST /market/refresh`, `/import/ibi`, `/import/ibi-statement` (monthly PDFs, one or many, any date), `/import/provident`, `/provident/entry`, `/shadow/portfolios`, `/shadow/orders`, `/shadow/target-weights` (the last three also by bearer token) |

---

## Mobile shell (< 1024px)

Below `lg` the app uses a bottom tab bar (היום · חתונה · + · כספים · עוד) and a fixed per-module section header
(`layout/_mobile_nav.html`); desktop keeps the purple navbar and module sidebars and must look unchanged.
- `/` renders `pages/today.html` (היום); on desktop it forwards to `/finances`. Renovation-only users are redirected.
- The tab-bar "+" opens the quick-add sheet (`layout/_quick_add.html` + `static/js/components/quick-add.js`):
  an expense on כספים pages, a task elsewhere. `window.AppToast(msg, actionLabel, onAction)` shows the undo pill.
- A page's own primary action marked `data-quick-add="+ מוזמן"` is lifted into the section header's end slot.
- New mobile-only UI goes in `lg:hidden` containers; old blocks it replaces become `hidden lg:block`.

## Services

- **`AuthMiddleware`** — per-request auth guard. Reads session, falls back to signed cookie. Lives in `services/auth_middleware.py`.
- **`CronService`** — APScheduler `BackgroundScheduler`. Two jobs: immediate startup run + daily 03:15. Calls `apply_recurring()`. When the VAPID keys are set it also runs the arena pushes at 08:40 and 21:00 (Asia/Jerusalem). At 23:30 (Asia/Jerusalem, after the US close) it refreshes the נטו price cache — only when `wealth_transactions` has rows; failures are logged, never raised.
- **`push_service`** — קריאה לזירה: Web Push via `pywebpush` (imported lazily). Morning push = today's mission (or the rest day `plan_today` recommends); evening push only on a day without a workout (streak at risk, or a way back in). A 404/410 from the push service deletes the subscription. Card: `#profile` on `/workouts` (`static/js/components/arena-push.js`); keys from `tools/generate_vapid_keys.py`.
- **`backup_service`** — creates ZIP archives of the SQLite DB; restore copies file back; monthly Excel export via openpyxl.
- **`cache_service`** — simple in-memory cache for statistics API responses.
- **`logging_service` / `production_logging`** — rotating file log at `logs/server.log`. Redirects print statements in production.

---

## Environment Variables

| Variable | Required | Purpose |
|---|---|---|
| `SESSION_SECRET_KEY` | **Yes** | Signs session and auth cookies. Missing = startup crash. |
| `USER_PASSWORD_YOSEF` | **Yes** | Login password for Yosef |
| `USER_PASSWORD_KARINA` | **Yes** | Login password for Karina |
| `USER_PASSWORD_TSAHALA` | For that login | Password for Tsahala (renovation-only) |
| `USER_PASSWORD_YONATAN` | For that login | Password for Yonatan (workouts-only) |
| `VAPID_PUBLIC_KEY` | For push | Base64url P-256 public key (the browser's `applicationServerKey`). Missing = arena push off. |
| `VAPID_PRIVATE_KEY` | For push | Base64url raw private key. Generate both with `python tools/generate_vapid_keys.py`. |
| `VAPID_SUBJECT` | No | `mailto:` contact sent to the push services (default `mailto:admin@example.com`). |
| `IMPORT_TOKEN` | No | Bearer token for `POST /api/transactions/import/auto` (the Gmail Apps Script in `tools/gmail_max_import.gs`). Unset = endpoint off. |
| `WEALTH_API_TOKEN` | No | Bearer token for the נטו paper-order routes (`POST /api/wealth/shadow/*`), so a strategy script can trade without a browser session. Unset = token path off (Yosef's session only). |
| `BUDGET_DB_PATH` | No | Override DB file location (used in tests) |
| `FORCE_DB_RESET=1` | No | Drop and recreate all tables at startup |
| `AUTH_ENABLED=0` | No | Disable auth (pytest only — requires `PYTEST_CURRENT_TEST`) |
| `RAILWAY_ENVIRONMENT` | No | Set by Railway; switches production mode |
| `ENVIRONMENT=production` | No | Alternative production flag |
| `ALLOWED_HOSTS` | No | Comma-separated trusted hosts override |
| `COOKIE_SAMESITE` | No | Override SameSite cookie attribute (dev only) |
| `COOKIE_SECURE` | No | Override Secure cookie attribute (dev only) |
| `SESSION_COOKIE_DOMAIN` | No | Override cookie domain (dev only) |

---

## Deployment

- **Docker:** Single worker enforced (`--workers 1`) to prevent multiple APScheduler instances
- **Platform:** Railway (auto-detected via `RAILWAY_ENVIRONMENT`)
- **Timezone:** `Asia/Jerusalem` (set in Dockerfile)
- **SQLite file:** Bind-mounted from host as `./budget.db` in docker-compose

---

## Key Patterns and Conventions

1. **No ORM** — all DB access is raw `sqlite3` with named-column `Row` factory
2. **No JS build step** — vanilla JS files are served directly as static files
3. **Inline migrations** — schema changes are added as `ALTER TABLE ADD COLUMN` checks in the module's `ensure_schema(conn)` under `app/backend/app/db/`, called in order by `initialise_database()`
4. **Idempotent recurrences** — `UNIQUE(recurrence_id, period_key)` constraint is the safety net
5. **`@public` decorator** — marks routes that bypass auth; scanned at startup to build matchers
6. **Hebrew UI, English code** — all identifiers, API routes, and variable names are English; all user-visible strings are Hebrew
7. **Amounts convention** — income is positive, expenses are negative (stored as `-abs(amount)`)
8. **Tests** use `BUDGET_DB_PATH` env var to point at a temp DB and `AUTH_ENABLED=0` to bypass auth
9. **Page scripts** live in `static/js/pages/<module>-<page>.js`, included with a plain `<script src="…?v=YYYYMMDD">` at the spot in the template where the script belongs (usually the end of the page's content); server data reaches them through one `<script type="application/json" id="<page>-data">` block read into `PAGE_DATA`. Bump `?v=` whenever the file changes — `sw.js` serves `/static/` cache-first by URL. No inline `<script>` in page templates.

---

## Running Locally

```bash
# From project root
pip install -r requirements.txt

# Required env vars
export SESSION_SECRET_KEY="your-secret-key"
export USER_PASSWORD_YOSEF="..."
export USER_PASSWORD_KARINA="..."

# Run
uvicorn app.backend.app.main:app --reload --port 8000
```

Or with Docker:
```bash
docker-compose up
```

### Lint, tests, CI

- `requirements-dev.txt` adds `ruff`, `pytest` and `pre-commit` on top of the runtime deps. Run `pre-commit install` once per clone.
- `ruff check .` must pass. Config lives in `pyproject.toml` (rules E, F, I, B, UP; line length 120 but E501 off; the few deliberate exceptions are listed there with their reason). `ruff format` is **not** applied to this codebase.
- `python -m pytest` (config in `pyproject.toml`). The suite builds a fresh temp database via `initialise_database()` and never touches `app/backend/data/budget.db`.
- `.github/workflows/ci.yml` runs lint + tests on every push to `main` and every PR, on Python 3.12 like the Dockerfile.

---

## AI workflow (Claude Code)

The session model is Fable; it does the thinking. Opus does the typing. Skills and agents live in `.claude/`.

| Ask | Use | What happens |
|---|---|---|
| A new feature or screen | `/feature <idea>` | Fable designs it with `feature-design`, writes `docs/specs/<date>-<slug>.md`, pauses for approval (`--go` skips), spawns the **`implementer`** agent (Opus) to build and test it, reviews the diff in-session, then ships. |
| Just the design | `/feature-design <idea>` | Three framings (straight / house style / subtraction), the generic detector, a Hebrew name, one signature detail, a spec file. No code. |
| A settled spec or a precise fix, no design needed | `Agent(subagent_type: "implementer")` | Opus implements from the spec, runs the pinned test suite, never commits. |
| Commit / push / PR | `/ship [-m "..."] [--main] [--no-pr]` | Preflight for stray `*.db`/backups/secrets, tests, `claude/<slug>` branch, conventional commit with attribution, push, PR via `gh` or the compare URL. |

Rules the skills enforce and every change should respect: Hebrew UI / English code; desktop pixel-identical unless the feature is desktop; derive, never store what rows already imply; inline idempotent migrations; no new dependencies or build steps; the implementer never touches git.

Existing task skills (`add-transaction-category`, `add-recurrence-frequency`, `api-endpoint`, `db-migration`, `wedding-vendor-workflow`) encode the exact code patterns; the implementer reads the ones that apply.
