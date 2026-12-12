# דוח חודשי — wealth-ibi-statement

**Date:** 2026-12-12 · **Module:** wealth (נטו) · **Who:** Yosef only

## In one line
Once a month Yosef drops the PDF statement IBI emails him onto נטו, and the IBI portfolio is brought up to that
date: positions, cash, dividends, tax withheld and the account fee — no typing, no Spark export.

## The signature
**The statement is the truth.** After every upload the portfolio's value on the statement date equals the
statement's "סה"כ" to the agora; whatever the ledger cannot explain from the movement lines is closed
automatically (a position change becomes a trade at the month-end price, a cash gap becomes a deposit or
withdrawal) and listed back to him in plain Hebrew as "משוער".

## Framings considered
- A (straight): a form to type holdings by hand — lost: eleven positions a month, nobody does it twice.
- B (house style): **chosen** — the default answer is right with zero taps: upload, and the ledger reconciles itself to the statement.
- C (subtraction): only the existing CSV/Excel import — lost: the monthly email is a PDF; the CSV needs a manual Spark export.

## Behaviour
Block 7 of the page ("הוספת נתונים"): a new first button **"דוח חודשי מ-IBI (PDF)"** (file input, `.pdf`).
The existing "ייבוא מ-IBI" is relabelled **"קובץ תנועות (CSV / Excel)"**. In the empty state the sentence becomes
"עוד אין כאן נתונים. מתחילים בדוח החודשי של IBI או ביתרה של קופת הגמל."

After an upload: toast "הדוח של <dd/mm/yyyy> נקלט" and, under the buttons, a short result panel that stays until
the next action:
- first statement: "התיק נפתח ב-<date>: <n> ניירות, שווי ₪<total>."
- later statements: "<n> דיבידנדים, <n> עמלות" and one line per estimated item, e.g.
  "קנייה משוערת: 3 TSM לפי שער סוף החודש", "מכירה משוערת: 2 ZS לפי שער סוף החודש",
  "הפקדה משוערת: ₪1,200" / "משיכה משוערת: ₪300", and "שורות שלא זוהו: <n>" with the raw lines in a `<details>`.
Then the page reloads data and runs the price refresh, as after any import.
Errors (Hebrew, 422): not an IBI statement ("לא זיהיתי דוח חודשי של IBI בקובץ"), statement not newer than the
portfolio's last row ("הדוח של <date> כבר נקלט"), unreadable PDF.

Desktop/mobile: only block 7 changes.

## How a statement becomes ledger rows
PDF text comes from `pypdf` (`page.extract_text()`); Hebrew arrives in visual (reversed) order, so every keyword
is matched in both directions (`kw in line or kw[::-1] in line`) and dates embedded in Hebrew text are reversed
(`6202/01/13` → `31/10/2026`). Only lines that start with a digit are data. The shape of the extracted lines (the numbers here are invented; the layout, keywords and column order are real):

```
' :םויל ונלצא ךנובשח בצמ תא גיצהל םידבכתמ וננה6202/01/13'
'21.63 3,244.50 2,900.00 10000.00 10.00  COCA-COLA (KO) 00110171'
'43.26 6,489.00 5,100.00 40000.00 5.00  TAIWAN SEMI(TSM 00112938'
'32.45 4,866.75 5,300.00 25000.00 6.00  ZS US 20001157'
'0.03 5.00 1500.00  דיבידנד/ריבית WCPRF US 60473907'
'2.63 394.75 תיפסכ הרתי'
'0.00 0.00 0.00 0.00 50.00  סמ ןגמ62 09993983'
'1.08 162.23 0.00 324.45 50.00 ב"הרא רלוד 00099028'
'100.00 15,000.00 סה"כ'
'02/10/26 63.25 0.00 0.00 320.00 4.00 ביד/פה KO US      /דיב 99028 01/10/26'
'02/10/26 62.25 0.00 0.00 320.00 -1.00 חסמ/שמ KO US      /מסח 99028 01/10/26'
'09/10/26 62.15 0.00 0.00 321.00 -0.10 סמ/שמ TSM US      /מס 99028 08/10/26'
'09/10/26 0.40 0.00 0.00 100.00 0.40    םילובקת סמהדקפה 62 9993975 09/10/26'
'02/11/26 0.00 0.00 -15.00 0.00 0.00 לוהינ/שומיש ימדלופט.ד 900 31/10/26'
```

**Holdings lines** (page 1): `<% of portfolio> <value ILS> <cost ILS> <price> <quantity>  <name> <8-digit paper no.>`.
- `price` is in 1/100 of the currency unit (agorot / cents).
- Ticker: the text inside parentheses, closed or not (`COCA-COLA (KO)` → KO, `TAIWAN SEMI(TSM` → TSM); else the
  token before ` US` (`ZS US` → ZS); else `IL-<paper no.>`.
- USD rate: the `00099028` line (`324.45` → 3.2445). If absent, derive it from any USD holding (`value / (qty*price/100)`), else the cached rate.
- Currency of a holding: USD when `value ≈ qty*price/100*rate` (within 1%), ILS when `value ≈ qty*price/100`.
- Not securities: `00099028` (USD cash), paper numbers starting `0999`/`999` (tax bookkeeping, value 0), the
  "יתרה כספית" line and "דיבידנד/ריבית" receivable lines (4 numbers, no quantity). Their money is cash.
- Total: the `סה"כ` line. **Cash = total − Σ security values** (one ILS balance, as the engine models it).
- Statement date: the reversed `dd/mm/yyyy` on the "מצב חשבונך" line.

**Movement lines** (pages 2+): `<value date> <balance after> <commission> <amount> <rate> <quantity> <type><name> <paper no.> <execution date>`; the event date is the execution date (last token).
- Dividend: type `הפ/דיב`, name `דיב/ US <TICKER>`; quantity = gross USD. Its tax lines the same day and ticker:
  `מש/מסח` (foreign withholding) and `מש/מס` (Israeli tax), quantities negative USD. One ledger row per
  (date, ticker): `DIVIDEND`, `asset_ticker=<TICKER>`, `quantity=1`, `price_native=<gross>`, `currency=USD`,
  `fx_rate_usd_ils=<rate>/100`, `tax_withheld_ils=(|מסח|+|מס|)*fx`.
- Account fee: type `ד.טפול` → `FEE`, `asset_ticker="ACCOUNT_FEE"`, ILS, amount = `|amount|`.
- Tax bookkeeping papers (`999…`): skipped silently.
- Anything else on a real security or cash: not guessed — returned in `unparsed` (raw line). The reconciliation below still closes the books.

**First statement of a portfolio (empty ledger) — opening**, all rows timestamped at the statement date 12:00:
`DEPOSIT` of the total; one `BUY` per security at the statement price, commission 0, with **`basis_ils` = the
statement's "עלות רכישה"** (see Data); the month's movement lines are NOT imported (the snapshot already includes them).

**Later statement** (statement date after the portfolio's last row; otherwise 422):
1. Movement lines with execution date after the last ledger timestamp → dividend / fee rows at their own dates.
2. At the statement date: for every ticker, `statement qty − ledger qty` → `BUY` (delta>0) or `SELL` (delta<0) at the
   statement price, commission 0, tax 0, reported as estimated. A `SELL` of the whole position when the ticker left the statement uses the last cached price.
3. Cash gap = statement cash − ledger cash after 1–2 → `DEPOSIT` (gap>0) or `WITHDRAWAL` (gap<0) when `|gap| ≥ 0.01`, reported as estimated.
4. Invariant (asserted before commit, otherwise rollback and 500): ledger cash + Σ qty×price×rate equals the statement total within 0.05 ₪.

Both cases upsert into `wealth_prices` at the statement date: each security's price (`/100`) under its ticker and `USDILS=X`.
So a ticker Yahoo does not know still has a price every month.

## Data
- `wealth_transactions.basis_ils REAL NULL` — inline migration in `db/wealth.py` (`PRAGMA table_info`, `ALTER TABLE ADD COLUMN`).
  "The tax cost of this BUY when it is not what was paid" — only opening positions carry it. It is a fact from the
  statement, not derivable. Engine: `Txn.basis_ils: float | None = None`, included in `COLUMNS`/insert/load; wherever a
  BUY builds a lot (`tax.unrealized_liability`, `PaperAccount.from_ledger`) cost = `basis_ils` when not null, else
  `notional + commission` as today. Cash effects never use it.
- Nothing else stored. `estimated` flags live only in the import response.

## Engine corrections (from the statement's own fee notes)
- `IBI_COSTS.fx_spread_pct = 0.007` and `SHADOW_COSTS.fx_spread_pct = 0.007` (IBI charges 0.7% under $15,000 per conversion, 0.5% above; use 0.7%). Update tests that hard-code the old 0.2%.
- `market.refresh`: one ticker failing or returning nothing must not fail the others (catch per ticker, report 0 rows).

## API
`POST /api/wealth/import/ibi-statement` — multipart `file` (PDF), `portfolio_id` (default `ibi-spark`, name "תיק IBI"). Yosef only (middleware).
Response: `{statement_date, total_ils, opening: bool, holdings: n, inserted: n, dividends: n, fees: n,
estimated: [{kind: "BUY"|"SELL"|"DEPOSIT"|"WITHDRAWAL", ticker?, quantity?, amount_ils?}], unparsed: [raw lines]}`.
pypdf is imported lazily inside the handler/engine function. No FX fetch is needed (the statement carries its own rate).

## Files to touch
- `app/backend/app/services/wealth/statement.py` — new: `extract_lines(pdf_bytes)`, `parse_statement(lines) -> Statement` (pure, no DB), `import_statement(conn, statement, portfolio_id, name)`.
- `services/wealth/ledger.py`, `tax.py`, `broker.py`, `config.py`, `market.py` — as above.
- `db/wealth.py` — the `basis_ils` migration. `api/wealth.py` — the route.
- `templates/pages/wealth.html`, `static/js/pages/wealth-terminal.js` (bump `?v=`), `static/css/wealth.css` — button, relabel, result panel.
- `requirements.txt` — `pypdf` pinned (approved by the user). `CLAUDE.md` — the route, the column, the dependency.

## Acceptance criteria
1. `parse_statement` on a text fixture shaped like the sample: date, rate, total, each holding (ticker, qty, price, currency, cost, value), cash = total − securities; tax papers, USD cash and receivable lines are not holdings.
2. Opening import: portfolio value at the statement date == statement total (±0.05); `/holdings` shows each ticker with `cost_ils` == the statement's cost; unrealized tax uses that cost; no dividend rows from the opening month.
3. Second statement with one more share of a ticker, one position gone, a dividend with both tax lines, the ₪15 fee and extra cash: rows as specified, `estimated` lists the BUY, the SELL and the DEPOSIT/WITHDRAWAL, value == total (±0.05), fees include 15, tax paid includes the dividend tax.
4. Re-uploading the same statement → 422 "כבר נקלט", nothing written. A non-IBI PDF → 422. A fixture with reversed and non-reversed Hebrew keywords both parse.
5. `extract_lines` reads a real PDF: a minimal one-page PDF built by hand in the test (Latin text lines) round-trips.
6. Old databases get `basis_ils` by migration; rows without it behave exactly as before (existing engine tests unchanged apart from the 0.7% spread).
7. Browser: the PDF button exists, an upload (route stubbed or fixture) shows the result panel; no console errors.
8. `ruff check .` and the wealth tests pass.

## Tests to add
`tests/test_wealth_statement.py` (criteria 1–6, fixture text with invented numbers), additions to `tests/test_wealth_page_browser.py` (7).

## Out of scope
Parsing buy/sell movement lines (no real example yet — they land in `unparsed` and the snapshot diff covers them);
exact trade dates, commissions and realized tax inside the month; USD cash as its own balance; Spark full-history
import replacing the opening snapshot; committing any real statement to the repo.

## Open questions
None. Yosef chose to start from the statement snapshot (2026-12-12).
