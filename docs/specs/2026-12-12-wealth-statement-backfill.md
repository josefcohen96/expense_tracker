# השלמת עבר — wealth-statement-backfill

**Date:** 2026-12-12 · **Module:** wealth (נטו) · **Who:** Yosef

## In one line
Yosef picks any IBI monthly PDFs — old ones, already-imported ones, several at once, in any order — and each
one settles into the ledger on its own date, so the chart grows backward instead of answering 422.

## The signature
**Any order, same books.** Select the whole folder of statements; the result is the ledger that uploading
them oldest-to-newest would have produced, and the portfolio's value on every statement day already in the
ledger does not move by an agora. No "delete the portfolio and start over".

## Framings considered
- A (straight): a separate "import historical statement" button with a date picker — lost: the PDF already
  carries its date; a second button is a decision the user should not have to make.
- B (house style): the statement is the truth *on its date, wherever that date falls*; the same button
  takes many files and each finds its place — **chosen**.
- C (subtraction): keep refusing, but offer "rebuild from scratch" (delete + re-upload all) — lost: needs
  every PDF again and throws away CSV-imported trades.

## Behaviour

### The rule (replaces "a statement not newer than the last row is refused")
A statement dated `h` (rows stamped `h` 12:00) is placed by where `h` falls in the portfolio's ledger.
Call a **closing row** a `BUY` / `SELL` / `DEPOSIT` / `WITHDRAWAL` row stamped at exactly 12:00:00
(what a statement import writes to open or close the books). `DIVIDEND` / `FEE` rows are facts and are
never deleted. The **next anchor** `N` is the earliest timestamp `> h` that has closing rows.

| Placement (`placement` in the response) | When | What happens |
|---|---|---|
| `opening` | empty ledger | as today |
| `latest` | `h` after every row | as today (dividends, fees, close on the total) |
| `refreshed` | closing rows already exist at `h` | those closing rows are deleted, then handled as one of the rows below/above — a re-upload repairs the day (e.g. picks up dividends the day lost when it was the opening) |
| `start` | no rows before `h` (after the deletion above), rows after | the statement becomes the portfolio's opening: `DEPOSIT` of the total + a `BUY` per holding with `basis_ils`; its movement lines are ignored, as for any opening |
| `between` | rows before and after `h` | its dividends and fees are added, then closing rows at `h` bring the ledger to the statement's holdings and total |

For `start`, `between`, and `refreshed`-with-later-rows there must be a next anchor `N`; then **N is re-closed**:

1. Before changing anything, record the target state after all rows `<= N`: quantity per ticker and cash.
2. Delete the closing rows at `N`. Remember, per ticker, their price, currency, fx and (if any) `basis_ils`
   and quantity.
3. With the new rows at `h` in place, compute state through `N` again and write new closing rows at `N`
   that reach the recorded target: per ticker a `BUY`/`SELL` of the difference, then one
   `DEPOSIT`/`WITHDRAWAL` for the cash gap (skip gaps under 0.01).
   - Price/currency/fx for a ticker at `N`: from the deleted rows at `N`; else `wealth_prices` on `N`'s day
     (every statement stores its holdings' prices and `USDILS=X` there); else the last cached close `<= N`;
     else the ticker's last trade price in the ledger. Fx at `N`: deleted rows' fx, else cached `USDILS=X` on `N`'s day.
   - Basis: when the deleted `BUY` at `N` carried `basis_ils = B` for quantity `Q`, a new `BUY` of `d` units
     carries `basis_ils = round(B * d / Q, 2)` (the statement's average cost applied to the units added).
     Otherwise no basis.
4. Rows after `N` are untouched.

If rows exist after `h` but there is no next anchor (only CSV-imported trades later), refuse:
422 `"אחרי {dd/mm/yyyy} יש בתיק רק תנועות מקובץ, בלי דוח חודשי — אי אפשר לשבץ דוח באמצע"`. Nothing is written.

Dividends and fees of a non-opening statement: a movement is added when it is `<= h`, after the
portfolio's first row, and no row with the same `(timestamp, asset_ticker, action)` exists (replaces the
`at <= last` test, which is the same thing for `latest`).

Invariants, checked before commit, all-or-nothing (rollback + the existing 500 "הדוח לא התאזן"):
- at `h`: positions equal the statement's holdings and cash + holdings value equals its total (existing check);
- after `N` (when re-closed): every ticker quantity equals the recorded target (1e-6) and cash equals the
  recorded cash within `INVARIANT_TOLERANCE`.

As today, the statement's prices and fx are upserted into `wealth_prices` for `h`'s day. `AlreadyImported`
is removed.

### Several files at once
The file input gets `multiple`. The route takes one or more files (same field name `file`), parses all,
sorts them by statement date ascending (ties: upload order) and imports them one by one, each in its own
transaction. A file that fails does not stop the others.

### The page (`/wealth`, same on mobile and desktop — no layout change)
- Button label unchanged: "דוח חודשי מ-IBI (PDF)". Under the add-data buttons, one hint line in the existing
  muted style: "אפשר לבחור כמה דוחות יחד, גם ישנים — כל דוח משתבץ בתאריך שלו".
- Toast: one file → "הדוח של 31/08/2026 נקלט"; several → "נקלטו 5 דוחות".
- Result panel: one block per imported statement, in date order, each opening with its date and placement:
  - `opening`: existing sentence "התיק נפתח ב-…".
  - `start`: "ההיסטוריה מתחילה עכשיו ב-31/08/2026: 7 ניירות, שווי ₪…".
  - `between`: "31/08/2026 שובץ בין הדוחות: 2 דיבידנדים, 1 עמלות" + the estimated list.
  - `latest`: "31/08/2026: 2 דיבידנדים, 1 עמלות" + the estimated list (today's text with the date in front).
  - `refreshed`: "31/08/2026 עודכן: …" followed by the same content as the placement it resolved to.
  - Estimated lines and the "שורות שלא זוהו" details: unchanged.
  - Failed files, after the blocks, in the error colour: "`<file name>`: `<reason>`".
- After the batch the page calls `afterWrite()` once (it already refreshes prices; `refresh_all` starts at
  the ledger's earliest row, so the new earlier months get their closes).
- No confirm dialog. The existing portfolio delete + undo is unchanged.

## Data
No schema change. Nothing new is stored: placement, anchors and targets are derived from the ledger rows
on each import. Deleting closing rows is `DELETE FROM wealth_transactions WHERE id IN (...)` inside the
import's transaction.

## API
`POST /api/wealth/import/ibi-statement` (Yosef only, unchanged access) — multipart, `file` one or more times,
`portfolio_id` (default `ibi-spark`).

Response 200:
```json
{"statements": [{"filename": "...", "statement_date": "2026-08-31", "placement": "start",
                 "refreshed": false, "opening": true, "total_ils": 0, "holdings": 0, "inserted": 0,
                 "dividends": 0, "fees": 0, "estimated": [], "reclosed": "2026-11-30", "unparsed": []}],
 "failed": [{"filename": "...", "detail": "לא זיהיתי דוח חודשי של IBI בקובץ"}]}
```
- `placement` is one of `opening|start|between|latest`; `refreshed` is true when closing rows at that date
  were replaced. `opening` (bool) = placement in `opening|start`. `reclosed` = the next anchor's date or null.
  `estimated` lists the closing rows written at `h` only.
- When no statement was imported, the route answers with the first failure's status and detail, as today
  (422 unreadable / not a statement / no anchor, 400 ValueError, 500 does not reconcile).

## Files to touch
- `app/backend/app/services/wealth/statement.py` — `import_statement` gains the placement logic and the
  re-close of the next anchor; remove `AlreadyImported`; small private helpers (state through a timestamp,
  closing rows at a timestamp, price at an anchor). Update the module docstring.
- `app/backend/app/api/wealth.py` — the route takes `list[UploadFile]`, sorts by date, per-file results,
  new 422 text; remove the `AlreadyImported` branch.
- `app/frontend/static/js/pages/wealth-terminal.js` — send all selected files in one request; render the
  per-statement blocks and failures; toast wording.
- `app/frontend/templates/pages/wealth.html` — `multiple` on the statement input, the hint line, bump the
  script's `?v=`.
- `app/frontend/static/css/wealth.css` — only if the hint/blocks need a rule (under `.wealth`); bump `?v=` if touched.
- `tests/test_wealth_statement.py` — new tests below; rewrite the two tests that assert the old refusal
  (`test_the_same_statement_twice_writes_nothing`, `test_route_opens_then_refuses_the_same_statement`,
  `test_route_says_why_an_older_statement_is_refused`) to the new behaviour.
- `CLAUDE.md` — the statement paragraph ("A statement not newer than… is refused") and the API row.

## Acceptance criteria
1. Ledger opened from statement B; uploading older statement A makes A the opening; positions and cash
   after B's date are identical to before; the portfolio's first row is at A's date.
2. Ledger with statements A and C; uploading B (between) adds B's dividends/fees, closes on B's total at
   B's date, and positions and cash after C's date are unchanged.
3. Uploading A, B, C in any of the six orders, then re-uploading all three in one batch, yields the same
   ledger rows (ignoring ids) as uploading A, B, C once in order.
4. Re-uploading the only statement of a portfolio leaves the ledger rows identical (ignoring ids).
5. One request with several PDFs in reverse order imports them oldest first; a non-statement among them is
   reported in `failed` and the others are imported.
6. A historical statement with later rows but no later closing rows is refused with 422 and writes nothing.
7. A re-close that cannot reach the recorded target writes nothing (500).
8. A `BUY` written by a re-close for a ticker whose deleted row carried `basis_ils` carries the
   proportional basis.
9. `import app.backend.app.main` still does not load pandas; `ruff check .` and the full suite pass.
10. On `/wealth`, selecting two PDFs shows two dated blocks and one toast; desktop layout is otherwise unchanged.

## Tests to add (tests/test_wealth_statement.py, invented numbers only)
- `test_an_older_statement_becomes_the_opening` — AC 1, incl. first-row date and `placement == "start"`.
- `test_a_statement_between_two_others_keeps_the_later_day` — AC 2.
- `test_any_order_then_one_batch_gives_the_same_books` — AC 3 (parametrised over orders; compare rows sans id).
- `test_the_same_statement_twice_changes_nothing` — AC 4, `refreshed is True`.
- `test_reupload_recovers_dividends_the_opening_dropped` — B opens, A added, B re-uploaded → B's dividends exist.
- `test_reclose_keeps_statement_basis_proportionally` — AC 8.
- `test_no_later_statement_day_is_refused` — AC 6.
- `test_route_takes_many_files_oldest_first` and `test_route_reports_a_bad_file_and_imports_the_rest` — AC 5.
- A third synthetic statement builder (`third_statement`) next to the existing two.

## Out of scope
- Storing the PDFs or parsed statements; per-statement undo; a statements list screen.
- Backfilling CSV/Excel exports or provident statements (their importers keep their "newer only" rule).
- Any change to valuation, tax or performance code.

## Open questions
None.
