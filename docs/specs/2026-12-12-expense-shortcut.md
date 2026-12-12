# בלי לפתוח — expense-shortcut

**Date:** 2026-12-12 · **Module:** finances / shell · **Who:** Yosef & Karina, each on their own iPhone

## In one line
An iPhone Shortcut (home-screen icon, Shortcuts widget, lock screen, Action Button, Back Tap or Siri) that adds an expense without opening the app: type the amount, pick what it was for, and the phone answers with where the month stands.

## Why a Shortcut and not a widget
iOS gives a home-screen web app no widgets and ignores the manifest's `shortcuts`. A link opened from a widget lands in Safari, not in the installed app (separate login). The one thing iOS does let any web service have is the Shortcuts app calling an HTTP endpoint. So the app's part is: a personal link per person, two small endpoints, and a page that walks through building the shortcut once.

## The signature
**The answer reads like the card company's SMS, plus the line the bank never sends.** After saving, the phone shows:

```
נשמר ₪45 · אוכל בחוץ
החודש: ₪1,230 על אוכל בחוץ
```

And the category list the shortcut shows is in *your* order (the same "לפי השימוש שלך" order as the quick-add sheet), the payer is whoever's link it is, and the account is that person's default (`DEFAULT_ACCOUNT_BY_USER`). Nothing to choose except amount and category.

## Framings considered
- A (straight): one `SHORTCUT_TOKEN` env var, a POST that answers `{"ok": true}`. Lost because it cannot tell Yosef from Karina, needs a Railway variable per person, and the reply says nothing.
- B (house style): a personal link derived from the session secret (nothing stored), categories in the person's own order, a reply that states the month's total for that category. **Chosen.**
- C (subtraction): no server work, a shortcut that opens `/finances` with the sheet open. Lost because iOS opens it in Safari, outside the installed app, and asks for a login.

Calendar: nothing. Messaging: a one-line reply, no screen. Board game: nothing. Bank statement: the "חויבת ב-₪45" SMS tone, taken for the reply.

## Behaviour

### The page `/more/shortcut` (mobile and desktop: the same narrow page, like `/more`)
Reached from a new row on `/more`, first in the "נתונים" group:
`⚡ הוצאה בלי לפתוח` / sub-line `קיצור באייפון: סכום, קטגוריה, נשמר`.
Hidden for module-only logins (Tsahala, Yonatan); the route redirects them to `home_path_for(user)`.

Page content (`dir="rtl"`, section header `בלי לפתוח`):
1. Lead: `קיצור אחד באייפון שמוסיף הוצאה בלי לפתוח את האפליקציה. בונים אותו פעם אחת, ואז שמים אותו במסך הבית, במסך הנעילה או בכפתור הפעולה.`
2. Card `הקישורים של {display name}` with two rows, each a read-only LTR field and a `העתק` button (toast `הועתק`):
   - `קישור הקטגוריות` → `{origin}/api/shortcut/{token}/categories`
   - `קישור ההוספה` → `{origin}/api/shortcut/{token}/expense`
   Under them: `הקישורים אישיים: כל הוצאה שנכנסת דרכם נרשמת על שם {display name}.`
3. Numbered steps `איך בונים` (action names are shown in English in an LTR span, since that is how the Shortcuts app labels them on an English phone, with the Hebrew explanation beside each):
   1. `פותחים את אפליקציית קיצורים (Shortcuts) ← + ← קיצור חדש.`
   2. `Ask for Input` — `סוג: Number, שאלה: "כמה?"`
   3. `Get Contents of URL` — `מדביקים את קישור הקטגוריות.`
   4. `Choose from List` — `שאלה: "על מה?"`
   5. `Get Contents of URL` — `מדביקים את קישור ההוספה. Method: POST, Request Body: JSON, ושני שדות: amount = Provided Input, category = Chosen Item.`
   6. `Show Notification` — `התוכן: Contents of URL.`
   7. `נותנים שם ("הוצאה"), ואז: שתף ← הוסף למסך הבית. אפשר גם כווידג'ט של קיצורים, במסך הנעילה, או בכפתור הפעולה.`
4. Button `לשלוח הוצאת ניסיון`: none. (No test button: a test would create a real row.) Instead a line: `הוספתם? ההוצאה תופיע בעמוד התנועות כמו כל הוצאה אחרת.`
5. `להחליף קישורים` (secondary button): rotates the token. The old links stop working at once, the fields update, and `AppToast('הקישורים הוחלפו. הקיצור הישן הפסיק לעבוד', 'בטל', restore)` restores the previous ones. No confirm dialog.

Empty/error states: if the fetch for rotation fails → toast `לא הצלחנו להחליף את הקישורים`.

### The shortcut's two calls (no session; the token in the path is the login)
- Categories: a JSON array of strings, the person's own order, each `"{emoji} {name}"` (just the name when there is no emoji). Income categories are not in it.
- Add: creates one ordinary transaction dated today, payer = the token's person, account = `default_account_id(user)` (else the same fallback the quick-add options use), `notes` = the optional note, amount stored negative. Answers `text/plain; charset=utf-8` with the two-line reply above. The second line's total = sum of this calendar month's expenses in that category, both payers, this row included, formatted `₪1,230` (no decimals when whole, else 2).
- Every failure also answers plain Hebrew text (so the notification shows it): `הקישור לא תקין` (401), `סכום לא תקין` (400), `קטגוריה לא מוכרת` (400).

Desktop: nothing changes besides the new row on `/more` (which already exists on desktop) and the new page.

## Data
Nothing new in the schema.
- The token is **derived, never stored**: `URLSafeSerializer(SESSION_SECRET_KEY, salt="shortcut-link").dumps({"u": "<USERNAME>", "v": <version>})`.
- `system_settings` key `shortcut_link_version:<USERNAME>` holds the version (absent = 1). Rotating writes current + 1; undo writes it back. A token is valid only when its `v` equals the current version and its `u` is `YOSEF` or `KARINA` and resolves to a household `users` row.
- The month total is a `SELECT SUM` at reply time.

## API
New file `api/shortcut.py`, router prefix `/api/shortcut`. Logic in new `services/shortcut_link.py` (`make_token(conn, user)`, `user_from_token(conn, token)`, `rotate(conn, user)`, `restore(conn, user, version)`).

| Method | Path | Who | Shape |
|---|---|---|---|
| GET | `/api/shortcut/{token}/categories` | `@public`, valid token | `["🛒 סופר", "🍽️ אוכל בחוץ", ...]` |
| POST | `/api/shortcut/{token}/expense` | `@public`, valid token | JSON (or form) `amount`, `category?`, `note?` → `text/plain` reply |
| POST | `/api/shortcut/rotate` | session, household only (403 for module-only logins) | `{}` → `{"token", "version"}`; `{"restore": n}` only when `n == current - 1` → same shape, else 400 |

Details:
- `amount`: number or string; accept `"45"`, `"45.5"`, `"45,5"`, `"₪45"`; must be > 0 and ≤ 1,000,000.
- `category`: matched after stripping a leading emoji and whitespace, against category names (exact, trimmed); a numeric id is also accepted. Income categories (`INCOME_CATEGORIES`) are refused as unknown. When `category` is missing or empty: `card_statement.guess_category(conn, note, None, categories)` (learns from past notes; falls back to `הוצאות בית`), and the reply's first line ends with ` (ניחוש)` when the source is `fallback`.
- `note`: trimmed, max 120 chars, empty → NULL.
- After the insert: `_invalidate_stats_cache()` (same as other transaction writes).
- The category order is the query already in `api/today.py::quick_add_options`. Move it into a shared function (e.g. `services/quick_add.py::ordered_expense_categories(conn, user_id)`) used by both; `quick_add_options` output must not change.
- Log hygiene: the token is in the URL, so mask it in access logs. Add a `logging.Filter` on `uvicorn.access` (installed where logging is configured) that rewrites `/api/shortcut/<anything>/` to `/api/shortcut/***/`.

Page route: `GET /more/shortcut` in `routes/home.py`, renders `pages/shortcut.html` with a `<script type="application/json" id="shortcut-data">` block `{"token", "version", "display"}`. The JS builds the two URLs from `location.origin`.

## Files to touch
- `app/backend/app/services/shortcut_link.py` — new: token derive / verify / rotate / restore.
- `app/backend/app/services/quick_add.py` — new: the shared category ordering (+ `CATEGORY_EMOJI` moves here, re-imported by `api/today.py`).
- `app/backend/app/api/shortcut.py` — new: the three routes.
- `app/backend/app/api/today.py` — use the shared ordering.
- `app/backend/app/main.py` — include the router.
- `app/backend/app/routes/home.py` — `/more/shortcut`; pass `show_shortcut` to `more.html`.
- `app/backend/app/services/logging_service.py` (or where uvicorn logging is set) — the masking filter.
- `app/frontend/templates/pages/shortcut.html` — new page (no inline script).
- `app/frontend/templates/pages/more.html` — the new row.
- `app/frontend/static/js/pages/more-shortcut.js` — new: copy buttons, rotate + undo. Included with `?v=20261212`.
- `app/frontend/static/css/main.css` — only if the page needs a class `more-*` does not cover (keep it minimal).
- `CLAUDE.md` — routes table row, a short paragraph under Finance Module, the `system_settings` key.

## Acceptance criteria
1. `GET /more` as Yosef or Karina shows the `הוצאה בלי לפתוח` row; as Yonatan/Tsahala it does not, and `GET /more/shortcut` redirects them.
2. `GET /more/shortcut` renders the two links containing a token that `user_from_token` resolves to the logged-in person.
3. `GET /api/shortcut/{token}/categories` without a session returns a JSON array of strings in the same order as `/api/quick-add/options` gives that person, with no income category.
4. `POST /api/shortcut/{token}/expense` with `{"amount": 45, "category": "🍽️ אוכל בחוץ"}` creates exactly one transaction: amount `-45`, today's date, the token's user, that user's default account, `recurrence_id` NULL; the response is `text/plain` with `נשמר ₪45 · אוכל בחוץ` and a second line whose total equals the month's sum for the category.
5. Amount strings `"45,5"` and `"₪45"` are accepted; `0`, negative, non-numeric and > 1,000,000 give 400 `סכום לא תקין` and no row.
6. An unknown or income category gives 400 `קטגוריה לא מוכרת` and no row. A missing category with a note that matches an earlier transaction's `notes` takes that transaction's category.
7. A tampered token, a token for a non-household user, or a token of an older version gives 401 `הקישור לא תקין` on both routes.
8. `POST /api/shortcut/rotate` makes the old token fail and the new one work; `{"restore": previous}` brings the old one back; any other `restore` value is 400.
9. The stats cache is invalidated after an add.
10. A uvicorn access-log record for `/api/shortcut/<token>/expense` is emitted with the token masked.
11. `/api/quick-add/options` returns exactly what it returned before.
12. `ruff check .` and the full pytest suite pass; `import app.backend.app.main` still does not load pandas.

## Tests to add
`tests/test_expense_shortcut.py`:
- `test_more_row_only_for_household`
- `test_shortcut_page_links_resolve_to_user`
- `test_categories_follow_quick_add_order_and_skip_income`
- `test_expense_creates_row_and_replies_with_month_total`
- `test_amount_formats_and_rejections`
- `test_unknown_and_income_category_rejected`
- `test_missing_category_guessed_from_note`
- `test_bad_tokens_are_401` (tampered, wrong user, old version)
- `test_rotate_and_restore`
- `test_access_log_masks_token`

## Out of scope
- A real iOS widget or native app; Android manifest shortcuts.
- A ready-made shortcut file (iOS only installs signed ones; signing needs a Mac).
- Adding tasks, income, or choosing date / payer / account from the shortcut.
- Undo from the notification (the row is edited or deleted in the transactions page like any other).
- A voice-only "45 קפה" recipe (the endpoint already tolerates a missing category, so it can be added later as a second recipe without server work).

## Open questions
None.
