# נטו — wealth-neto

**Date:** 2026-12-12 · **Module:** wealth (new) · **Who:** Yosef only

## In one line
Yosef's investments — the IBI self-directed account, the Harel provident fund and his paper-traded strategy
models — on one page that shows what each is really worth after fees, tax and the dollar, next to the S&P 500.
He opens it on the phone or desktop when he wants to know whether his picks and models beat simply holding the index.

## The signature
The strip at the top: **ברוטו ← אחרי עמלות ← אחרי עמלות ומס**, three returns for everything he owns, with one bar
split into "נשאר לך / מס / עמלות". Every other number on the page follows the truth mode chosen there. No broker
statement shows this, and the module is named after it.

## Framings considered
- A (straight): a portfolio list with holdings and a performance chart — lost: it is what the broker app already shows, gross.
- B (house style): **chosen** — the page is organised around one honest number (נטו): the same three-way truth
  switch drives chart, table and holdings; a paper model pays exactly the costs a real order would, so it can sit
  on the same chart as real money.
- C (subtraction): one net-worth number on היום — lost: היום is shared with Karina and this is Yosef-only; and the comparison against the index is the point.

## Behaviour

### Access
Only YOSEF. Everyone else (Karina, Tsahala, Yonatan, unknown usernames) is redirected from `GET /wealth*` to
their home and gets 403 on `/api/wealth*`, exactly like renovation is carved out. The link to the module appears
only for Yosef: a row in `/more` ("נטו", sub-label "השקעות, אחרי עמלות ומס"), a link in the desktop navbar next
to the renovation link, and in the footer list. No tab-bar change. Nothing about it on היום.

### The page — `GET /wealth`
One page, own dark look (like the arena has its own): ink-blue background `#0d1219`, panels `#141b25`, lines
`#263142`, text `#dbe2ec`, muted `#8492a6`, gold `#e8b04b` for total net worth only, up `#45c4a0`, down `#f0768b`.
RTL Hebrew; every number, ticker and date is `dir="ltr"` with tabular figures. It extends `layout/base.html`
like the other module pages so the mobile shell/section header keep working.
A working English reference implementation of every block below exists in
`D:\projects\wealth-terminal\frontend\src` (React) — port behaviour and layout from it to vanilla JS + Chart.js.

Top to bottom:

1. **Control bar** (sticky under the header; wraps on mobile). Three segmented controls:
   - מטבע: `₪ שקל` | `$ דולר`
   - מצב אמת: `ברוטו` | `אחרי עמלות` | `אחרי עמלות ומס`
   - טווח: `חודש` | `3 חודשים` | `מתחילת השנה` | `שנה` | `3 שנים` | `הכול` | `טווח` (the last reveals two date inputs "מ־" / "עד")
   Defaults: שקל, אחרי עמלות, הכול. Any change refetches and re-renders everything. The choice is kept in
   `localStorage` (`wealth_view_v1`).
2. **Truth strip** (the signature). "שווי כולל" (the last value of the net-worth line, in the chosen currency and
   mode, with a note: "כאילו לא שולמו עמלות ומס" / "אחרי כל העמלות" / "אחרי עמלות והמס שהיה משולם במכירה היום"),
   then "תשואה ברוטו", "אחרי עמלות" (note "X% לעמלות"), "אחרי עמלות ומס" (note "X% למס") — the one matching the
   current mode at full opacity, the others dimmed — then "עמלות ששולמו" and "נטל מס" in ₪. Under it the bar
   with legend "נשאר לך", "מס", "עמלות" (only when gross and after-tax returns are both positive).
3. **Chart** "צמיחה מתחילת התקופה". Chart.js line chart, one line per series: "הכול יחד" (gold, thicker),
   each real portfolio, each paper model, and "S&P 500" (grey, dashed). Toggle `% צמיחה` | `שווי`; in שווי the
   benchmark is not drawn. Above the chart a pill per line: colour dot, name, current reading, and in % mode the
   spread against the index ("+1.8% מול S&P", green/red). Tapping a pill hides/shows its line. Hovering/touching
   the chart updates the pills to that date (shown next to the title); leaving restores the latest values.
   All lines start at 0% at the window start.
4. **Table** "סיכון ועלות, זה מול זה". Columns: תיק · תשואה · שנתי · אלפא מול S&P · שארפ · ירידה מרבית · עמלות ששולמו ·
   נטל מס. Sortable by tapping a header (default תשואה, descending; arrow on the active column). Under each name
   its kind: "הכול יחד" / "מסחר עצמאי" / "קופת גמל" / "תיק נייר" / "מדד". Tapping a portfolio row opens it in block 5.
   Horizontal scroll on mobile.
5. **Inside a portfolio** "בתוך התיק". Tabs per portfolio. Total value, "נכון ל־<date>, לפי ₪<fx> לדולר";
   allocation bar with legend (tickers + "מזומן"); table נייר · יחידות · שער · שווי · רווח לפני מס · מס במכירה ·
   רווח אחרי מס; then "עלויות עד היום": "עמלות ברוקר", "המרת מטבע", "החלקה", "דמי ניהול", "דמי הפקדה", "מס שנוכה".
   A quiet "מחיקת התיק" link at the bottom: it does not delete immediately — `window.AppToast("התיק יימחק", "בטל", …)`
   and the DELETE call is sent only if the toast expires without undo (6 s).
6. **What-if** "ומה אם הכסף היה במקום אחר?" with the line "מזיזים הון בין קופת הגמל, התיק העצמאי ותיקי הנייר. החלוקה
   מאוזנת מדי יום, בטווח ובמצב האמת שנבחרו." A slider per real/provident/paper portfolio (weights shown normalised
   to 100%), "חזרה לחלוקה של היום", a small two-line sparkline, and a table: "החלוקה שלך" / "החלוקה של היום" /
   "S&P 500" × תשואה · שנתי · ירידה מרבית · שארפ. Computed in the browser from the `daily_return` arrays.
7. **Adding data** — a row of three buttons at the bottom of the page (and the whole page when empty):
   - "ייבוא מ-IBI" — file input (CSV / Excel) → `POST /api/wealth/import/ibi`. Success toast "נוספו N שורות"
     (+ ", M כבר היו"); on error, the list of bad rows is shown under the button ("שורה 6: …").
   - "דוח קופת גמל" — a small form: תאריך, יתרה, הפקדה (optional), דמי ניהול (optional) → `POST /api/wealth/provident/entry`;
     and a file input for a CSV/JSON of statements → `POST /api/wealth/import/provident`.
   - "תיק נייר חדש" — שם + הפקדה ראשונית (₪) → `POST /api/wealth/shadow/portfolios`.
   - "רענון שערים" — `POST /api/wealth/market/refresh`; toast "השערים עודכנו" or the error.

**Empty state** (no portfolios): only the heading "נטו", the sentence "עוד אין כאן נתונים. מתחילים בייבוא דוח
תנועות מ-IBI או ביתרה של קופת הגמל." and block 7. There is **no demo data** in this app.

**Errors**: a failed load shows one red line with the server's message, never a blank page. A portfolio that
cannot be valued (e.g. a ticker with no cached price) is left out and named in a gold notice
("לא נכלל בתרשים: <id>: <reason>. נסו 'רענון שערים'.").

Desktop: the only change outside `/wealth` is the extra navbar/footer link for Yosef. Everything else pixel-identical.

## Data
New file `app/backend/app/db/wealth.py` with `ensure_schema(conn)`, called last by `initialise_database()`
(finance → wedding → renovation → workouts → wealth). All `CREATE TABLE IF NOT EXISTS`; add the three tables to
the `FORCE_DB_RESET` drop list (children first).

- `wealth_portfolios` — `id TEXT PK, name TEXT NOT NULL, portfolio_type TEXT CHECK IN ('REAL','PROVIDENT','SHADOW'), description TEXT DEFAULT ''`
- `wealth_transactions` — the single event-sourced ledger, exactly the columns and CHECKs of `transactions` in
  `D:\projects\wealth-terminal\backend\wealth\db.py` (`id, timestamp, portfolio_id FK, portfolio_type, asset_ticker,
  action, quantity, price_native, currency, fx_rate_usd_ils, commission_ils, tax_withheld_ils`) + index on `(portfolio_id, timestamp)`.
- `wealth_prices` — `ticker, date, close, PK(ticker, date)`; the Yahoo cache, `USDILS=X` and implied fund NAVs included.

No CPI table: the engine takes `cpi=None` (ILS-quoted assets are then taxed on the nominal gain). Nothing derived
is stored: values, returns, lots, tax liability, fees are all replayed from the ledger on every request.

## Engine (port, do not redesign)
Copy `D:\projects\wealth-terminal\backend\wealth\{config,ledger,market,tax,valuation,performance,broker,analytics,shadow,importers}.py`
into a new package `app/backend/app/services/wealth/` (no re-exports in `__init__.py`). It is tested code; change only:
- table names → `wealth_portfolios`, `wealth_transactions`, `wealth_prices`; drop `db.py` (schema lives in `db/wealth.py`,
  connections come from `app.backend.app.db`); drop `seed_data.py` from the app (see Tests); drop `load_cpi`/`store_cpi` and pass `cpi=None`.
- `performance.xirr`: replace `scipy.optimize.brentq` with a plain bisection on `xnpv` (same bracket-widening, tolerance 1e-10). **scipy is not added.**
- `ShadowBroker.__init__` takes a required `conn` (no `db.connect()`), and does not call `init_schema`.
- `config.py`: remove `db_path`/`BACKEND_DIR`; keep everything else.
- pandas, numpy and yfinance must **not** be imported at app start: `routes/wealth.py` and `api/wealth.py` import
  `services.wealth.*` inside the request handlers (or one lazy `_engine()` helper), and `cron_service` inside the job.
- must pass `ruff check .` with the repo config.

`requirements.txt`: add `pandas`, `numpy`, `yfinance` pinned to versions that have Python 3.12 wheels (the user approved these three; nothing else).

## API
All under `/api/wealth`, router in `app/backend/app/api/wealth.py`, Yosef only (middleware). Port the handlers from
`D:\projects\wealth-terminal\backend\wealth\api.py`; domain errors (`ValueError`, `LookupError`) → 400 with the message; user-facing error strings in Hebrew where the route itself produces them.

| Method | Path | Notes |
|---|---|---|
| GET | `/portfolios` | list |
| GET | `/timeseries?mode&currency&start&end` | `{series:[{id,name,type,dates,pct,value,daily_return}], warnings}` |
| GET | `/leaderboard?mode&currency&start&end` | `{rows:[…]}`; NaN → null |
| GET | `/portfolios/{id}/holdings` | holdings, cash, total, `fees_by_kind_ils` |
| GET | `/portfolios/{id}/transactions?limit` | newest first |
| DELETE | `/portfolios/{id}` | deletes the portfolio and its ledger rows; 404 if unknown; `{deleted_rows}` |
| POST | `/market/refresh` | yfinance for every traded non-provident ticker + `^GSPC` + `USDILS=X`; 502 on network failure |
| POST | `/import/ibi` | multipart `file`, `portfolio_id` (default `ibi-spark`), optional `mapping` JSON; all-or-nothing, 422 with `errors` |
| POST | `/import/provident` | multipart `file` (CSV/JSON), `portfolio_id` (default `harel-gemel`) |
| POST | `/provident/entry` | `{portfolio_id?, date, balance, deposit?, management_fee?, deposit_fee?}` |
| POST | `/shadow/portfolios` | `{id, name, description?, initial_deposit_ils?, at?}`; 409 if exists. From the page the id is slugged from the name (`shadow-<n>` fallback for a Hebrew name). |
| POST | `/shadow/orders` | `{portfolio_id, action BUY/SELL/DEPOSIT/WITHDRAWAL, ticker?, quantity?, notional_ils?, price?, currency?, at?}` |
| POST | `/shadow/target-weights` | `{portfolio_id, weights, currency?, at?}` |

**Strategy scripts.** The three `/shadow/*` POST routes also accept `Authorization: Bearer <WEALTH_API_TOKEN>` so an
ML script on Yosef's machine can submit paper orders without a browser session. Follow the `IMPORT_TOKEN` pattern in
`api/transactions.py` (`@public` + constant-time token check); a request with neither a valid token nor a Yosef
session gets 401/403. `WEALTH_API_TOKEN` unset = the token path is off (session only).

**Prices on a schedule.** `CronService` gets one more daily job at 23:30 Asia/Jerusalem (after the US close) that
runs the same refresh as `/market/refresh`, only when `wealth_transactions` has rows; failures are logged, never raised.

## Files to touch
- `app/backend/app/services/access.py` — `WEALTH_USERS = {YOSEF}`, `WEALTH_PREFIXES = ("/wealth", "/api/wealth")`, `is_wealth_path`, `can_access_wealth`; `can_access_path` denies wealth paths to anyone not in `WEALTH_USERS` (checked before the "unknown user = full access" fallthrough). Update the module docstring.
- `app/backend/app/db/__init__.py` — import and call `wealth.ensure_schema`; reset list.
- `app/backend/app/db/wealth.py` — new.
- `app/backend/app/services/wealth/` — new package (engine).
- `app/backend/app/api/wealth.py`, `app/backend/app/routes/wealth.py` — new; register both in `main.py`.
- `app/backend/app/services/cron_service.py` — the 23:30 refresh job.
- `app/frontend/templates/pages/wealth.html` — new; data via one `<script type="application/json" id="wealth-data">` block (only what the JS needs to boot, e.g. whether any portfolio exists).
- `app/frontend/static/js/pages/wealth-terminal.js` — new, vanilla JS, Chart.js from `static/js/vendor`; included with `?v=20261212`. No inline script.
- `app/frontend/static/css/wealth.css` — new, scoped under a `.wealth` root class so nothing leaks into other pages.
- `app/frontend/templates/layout/base.html` — `show_wealth = current_username == 'YOSEF'`; navbar + footer links.
- `app/frontend/templates/pages/more.html` + `routes/home.py` if it passes the flags — the "נטו" row.
- `requirements.txt` — pandas, numpy, yfinance.
- `CLAUDE.md` — module section, tables, API row, access rule, env var `WEALTH_API_TOKEN`, cron job, the three new dependencies.
- `tests/` — see below.

## Acceptance criteria
1. `can_access_path("YOSEF", "/wealth")` and `"/api/wealth/leaderboard"` are True; False for KARINA, TSAHALA, YONATAN and an unknown username.
2. With auth enabled, Karina's `GET /wealth` is a 302 to `/`, her `GET /api/wealth/portfolios` is 403; `/more` shows the "נטו" row to Yosef and not to Karina.
3. A fresh database has the three `wealth_*` tables and they are empty; `GET /wealth` renders the empty state text; `GET /api/wealth/timeseries` returns `{"series": [], …}` without error.
4. Importing the engine modules does not happen at app import: after `import app.backend.app.main`, `"pandas" not in sys.modules` (checked in a subprocess).
5. Engine: every test of `D:\projects\wealth-terminal\backend\tests` (performance, valuation, tax & broker, market, importers, shadow) passes against the ported package — TWR under deposits/withdrawals, FX in both currencies, gross vs net vs tax, FIFO lots, provident fees, XIRR (bisection) to 1e-9.
6. With the synthetic test market loaded: `/timeseries` returns net-worth first and benchmark last with every `pct[0] == 0` for a window start; `/leaderboard` rows carry the eight displayed fields; `GROSS > NET_FEES` return for every portfolio and `NET_TAX` value ≤ `NET_FEES` value.
7. IBI import of the Hebrew-header CSV inserts once, reports duplicates on repeat, and writes nothing when one row is bad (422 with row numbers).
8. Provident entry reproduces the entered balance in `/holdings` (±0.02).
9. Shadow: create → BUY by `notional_ils` → target-weights works with a session; the same order with `Authorization: Bearer` works when `WEALTH_API_TOKEN` is set and is rejected with a wrong token or when unset and no session; an order on a REAL portfolio is 400.
10. `DELETE /api/wealth/portfolios/{id}` removes the portfolio and its rows only.
11. Browser, 375 px and 1440 px, with the synthetic market: the strip shows three returns; switching מטבע / מצב אמת / טווח changes the numbers; a pill toggles its line; a header tap re-sorts; a row tap opens the portfolio; sliders change "החלוקה שלך"; no horizontal page scroll at 375 px; no console errors.
12. `ruff check .` and the full `python -m pytest` pass; no other page's HTML changes for Karina.

## Tests to add
- `tests/wealth_seed.py` — test helper (not app code): the synthetic market + four simulated portfolios from `wealth-terminal/backend/wealth/seed_data.py`, writing into the `wealth_*` tables of a given connection.
- `tests/test_wealth_engine.py` — the ported pure-engine tests (performance, valuation, tax, broker, provident, market cache incl. the stubbed-yfinance gap fetch, importers, ShadowBroker) on an in-memory database built by `db/wealth.ensure_schema`.
- `tests/test_wealth_api_e2e.py` — criteria 3, 6–10 through `app_client`. Tests that seed must clean the `wealth_*` tables afterwards (the session DB is shared).
- `tests/test_wealth_access_e2e.py` — criteria 1, 2, 4 (auth-enabled client recipe from `test_workouts_access_e2e.py`).
- `tests/test_wealth_page_browser.py` — criterion 11, following `tests/test_pages_js_browser.py` / `test_workouts_arena_browser.py` (skips when Playwright is unavailable, like they do).

## Out of scope
- Demo/seed data in the app, CPI import, editing or deleting single ledger rows, dividends entered by hand.
- Benchmark with dividends (VOO total return); per-year tax-loss carry rules; USD cash balances.
- Anything on היום, the tab bar, the quick-add sheet, WhatsApp, or push.
- The standalone React project at `D:\projects\wealth-terminal` (left as is; it is the reference, not shipped).

## Open questions
None. Decided by Yosef on 2026-12-12: add pandas/numpy/yfinance; rebuild the screen in house style (Hebrew, no build step); no demo data in this app.
