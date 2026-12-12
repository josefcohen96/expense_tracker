"""בלי לפתוח: the iPhone expense shortcut — the personal link, its two public routes,
rotating the link, the /more row and page, and the access-log mask.

Logins go through a client with auth genuinely enabled (the recipe of
test_wealth_access_e2e.py), so the session user is really Yosef or Karina and the
token routes are really reached without a session.
"""
import importlib
import logging
import os
import re
import sqlite3
import sys
from datetime import date, timedelta

import pytest

PASSWORDS = {
    "yosef": "test-password-yosef",
    "karina": "test-password-karina",
    "tsahala": "test-password-tsahala",
    "yonatan": "test-password-yonatan",
}
PLAIN = "text/plain; charset=utf-8"


@pytest.fixture(scope="module")
def authed(tmp_path_factory):
    """A TestClient with real auth and its own fresh DB, plus that DB's path."""
    keys = (
        "BUDGET_DB_PATH", "AUTH_ENABLED", "USER_PASSWORD_YOSEF", "USER_PASSWORD_KARINA",
        "USER_PASSWORD_TSAHALA", "USER_PASSWORD_YONATAN", "SESSION_SECRET_KEY", "ALLOWED_HOSTS",
    )
    saved_env = {k: os.environ.get(k) for k in keys}

    tmp_db = tmp_path_factory.mktemp("shortcut_db") / "budget_shortcut_test.sqlite3"
    os.environ["BUDGET_DB_PATH"] = str(tmp_db)
    os.environ["AUTH_ENABLED"] = "1"
    for user, password in PASSWORDS.items():
        os.environ[f"USER_PASSWORD_{user.upper()}"] = password
    os.environ.setdefault("SESSION_SECRET_KEY", "pytest-only-not-for-production")
    os.environ.setdefault("ALLOWED_HOSTS", "testserver,localhost,127.0.0.1")

    def forget_app_modules():
        for mod_name in list(sys.modules):
            if mod_name.startswith("app.backend.app"):
                del sys.modules[mod_name]

    forget_app_modules()
    import app.backend.app.db as db_module
    importlib.reload(db_module)
    db_module.initialise_database()
    from fastapi.testclient import TestClient

    import app.backend.app.main as main_module
    client = TestClient(main_module.app)
    try:
        yield client, tmp_db
    finally:
        client.close()
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        forget_app_modules()


@pytest.fixture()
def client(authed):
    client = authed[0]
    client.cookies.clear()
    yield client
    client.get("/logout", follow_redirects=False)
    client.cookies.clear()


@pytest.fixture()
def conn(authed):
    c = sqlite3.connect(str(authed[1]))
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    try:
        yield c
    finally:
        c.close()


def _login(client, username):
    import app.backend.app.routes.auth as auth_routes
    auth_routes._login_attempts.clear()
    r = client.post("/login", data={"username": username, "password": PASSWORDS[username]}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r


def _token(conn, username):
    from app.backend.app.services import shortcut_link
    return shortcut_link.make_token(conn, username)


def _user_id(conn, name):
    return conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()["id"]


def _category_id(conn, name):
    return conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()["id"]


def _count(conn):
    return conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]


def _add(conn, user, category, amount, day=None, notes=None, account=None):
    conn.execute(
        "INSERT INTO transactions (date, amount, category_id, user_id, account_id, notes) VALUES (?, ?, ?, ?, ?, ?)",
        ((day or date.today()).isoformat(), amount, _category_id(conn, category), _user_id(conn, user), account, notes),
    )
    conn.commit()


# ─── criterion 1: the /more row and the page are the household's ───────────

def test_more_row_only_for_household(client):
    for user in ("yosef", "karina"):
        _login(client, user)
        more = client.get("/more")
        assert more.status_code == 200
        assert "הוצאה בלי לפתוח" in more.text and 'href="/more/shortcut"' in more.text
        assert "קיצור באייפון: סכום, קטגוריה, נשמר" in more.text
        client.get("/logout", follow_redirects=False)
        client.cookies.clear()

    for user, home in (("yonatan", "/workouts"), ("tsahala", "/renovation")):
        _login(client, user)
        more = client.get("/more", follow_redirects=False)
        assert more.status_code == 302 or "הוצאה בלי לפתוח" not in more.text
        page = client.get("/more/shortcut", follow_redirects=False)
        assert page.status_code == 302 and page.headers["location"] == home
        assert client.post("/api/shortcut/rotate", json={}).status_code == 403
        client.get("/logout", follow_redirects=False)
        client.cookies.clear()


# ─── criterion 2: the page's links resolve to the logged-in person ─────────

def test_shortcut_page_links_resolve_to_user(client, conn):
    import json

    from app.backend.app.services import shortcut_link

    for user, display in (("karina", "קארינה"), ("yosef", "יוסף")):
        _login(client, user)
        page = client.get("/more/shortcut")
        assert page.status_code == 200
        html = page.text
        assert "בלי לפתוח" in html and f"הקישורים של {display}" in html
        assert "more-shortcut.js?v=20261212" in html
        data = json.loads(re.search(r'id="shortcut-data">(.*?)</script>', html, re.S).group(1))
        assert data["display"] == display
        token = data["token"]
        assert f"/api/shortcut/{token}/categories" in html
        assert f"/api/shortcut/{token}/expense" in html
        person = shortcut_link.user_from_token(conn, token)
        assert person is not None and person["name"].upper() == user.upper()
        # no inline script on the page: only the JSON block and the page file
        page_part = html.split('id="shortcut-root"', 1)[1].split("more-shortcut.js", 1)[0]
        assert "<script>" not in page_part
        client.get("/logout", follow_redirects=False)
        client.cookies.clear()


# ─── criteria 3 + 11: the categories follow the quick-add order ────────────

def _old_quick_add_categories(conn, user_id):
    """The query quick_add_options ran before it moved to services/quick_add.py."""
    income = ("משכורת", "קליניקה")
    since = (date.today() - timedelta(days=180)).isoformat()
    return conn.execute(
        """
        SELECT c.id, c.name,
               SUM(CASE WHEN t.user_id = ? AND t.date >= ? THEN 1 ELSE 0 END) AS mine,
               COUNT(t.id) AS overall
        FROM categories c
        LEFT JOIN transactions t ON t.category_id = c.id AND t.recurrence_id IS NULL
        WHERE c.name NOT IN (?, ?)
        GROUP BY c.id
        ORDER BY mine DESC, overall DESC, c.name
        """,
        (user_id, since, *income),
    ).fetchall()


def test_categories_follow_quick_add_order_and_skip_income(client, conn):
    # Give Karina a clear favourite so the order is hers, not alphabetical.
    for _ in range(3):
        _add(conn, "Karina", "רכב", -10)
    _add(conn, "Yosef", "בריאות", -10)

    token = _token(conn, "KARINA")
    r = client.get(f"/api/shortcut/{token}/categories")
    assert r.status_code == 200
    names = r.json()
    assert all(isinstance(n, str) for n in names)
    assert "🚗 רכב" == names[0]
    assert not any("משכורת" in n or "קליניקה" in n for n in names)

    _login(client, "karina")
    options = client.get("/api/quick-add/options").json()
    expected = [(c["emoji"] + " " + c["name"]) if c["emoji"] else c["name"] for c in options["categories"]]
    assert names == expected

    # criterion 11: the options are exactly what the old query gave
    old = _old_quick_add_categories(conn, _user_id(conn, "Karina"))
    assert [c["id"] for c in options["categories"]] == [row["id"] for row in old]
    assert options["default_account_id"] == conn.execute(
        "SELECT id FROM accounts WHERE name = 'כרטיס אשראי'").fetchone()["id"]
    assert set(options) == {"today", "me", "people", "categories", "accounts", "default_account_id",
                            "wedding_categories", "renovation"}


# ─── criteria 4 + 9: one row, a two-line reply, the cache dropped ──────────

def test_expense_creates_row_and_replies_with_month_total(client, conn):
    from app.backend.app.services.cache_service import cache_service

    _add(conn, "Yosef", "אוכל בחוץ", -100)
    cache_service.set("statistics_full", {"x": 1})
    cache_service.set("top_expenses_3months", [1])

    token = _token(conn, "KARINA")
    before = _count(conn)
    last_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM transactions").fetchone()[0]
    r = client.post(f"/api/shortcut/{token}/expense", json={"amount": 45, "category": "🍽️ אוכל בחוץ"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == PLAIN
    assert _count(conn) == before + 1

    row = conn.execute("SELECT * FROM transactions WHERE id > ?", (last_id,)).fetchone()
    assert row["amount"] == -45
    assert row["date"] == date.today().isoformat()
    assert row["user_id"] == _user_id(conn, "Karina")
    assert row["account_id"] == conn.execute("SELECT id FROM accounts WHERE name = 'כרטיס אשראי'").fetchone()["id"]
    assert row["recurrence_id"] is None
    assert row["category_id"] == _category_id(conn, "אוכל בחוץ")
    assert row["notes"] is None

    total = conn.execute(
        "SELECT SUM(-amount) FROM transactions WHERE category_id = ? AND amount < 0 AND substr(date, 1, 7) = ?",
        (_category_id(conn, "אוכל בחוץ"), date.today().isoformat()[:7]),
    ).fetchone()[0]
    assert total >= 145
    first, second = r.text.split("\n")
    assert first == "נשמר ₪45 · אוכל בחוץ"
    assert second == f"החודש: ₪{int(total):,} על אוכל בחוץ"

    assert cache_service.get("statistics_full") is None
    assert cache_service.get("top_expenses_3months") is None

    # Yosef's link pays from his own default account
    r = client.post(f"/api/shortcut/{_token(conn, 'YOSEF')}/expense", json={"amount": "12.5", "category": "אוכל בחוץ"})
    assert r.status_code == 200
    assert r.text.startswith("נשמר ₪12.50 · אוכל בחוץ")
    row = conn.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT 1").fetchone()
    assert row["user_id"] == _user_id(conn, "Yosef")
    assert row["account_id"] == conn.execute("SELECT id FROM accounts WHERE name = 'מזומן'").fetchone()["id"]


# ─── criterion 5: amounts ──────────────────────────────────────────────────

def test_amount_formats_and_rejections(client, conn):
    token = _token(conn, "YOSEF")
    url = f"/api/shortcut/{token}/expense"

    for raw, stored in (("45,5", -45.5), ("₪45", -45), ("45", -45), (" 45.5 ", -45.5), ("1,230", -1230)):
        r = client.post(url, json={"amount": raw, "category": "פנאי"})
        assert r.status_code == 200, (raw, r.text)
        assert conn.execute("SELECT amount FROM transactions ORDER BY id DESC LIMIT 1").fetchone()[0] == stored

    # a form body works too
    r = client.post(url, data={"amount": "7", "category": "פנאי"})
    assert r.status_code == 200, r.text

    before = _count(conn)
    for raw in (0, -5, "-5", "abc", "", None, 1_000_001, "1000000.01", True):
        r = client.post(url, json={"amount": raw, "category": "פנאי"})
        assert r.status_code == 400, raw
        assert r.text == "סכום לא תקין"
        assert r.headers["content-type"] == PLAIN
    r = client.post(url, json={"category": "פנאי"})
    assert r.status_code == 400 and r.text == "סכום לא תקין"
    assert _count(conn) == before

    assert client.post(url, json={"amount": 1_000_000, "category": "פנאי"}).status_code == 200


# ─── criterion 6: categories ───────────────────────────────────────────────

def test_unknown_and_income_category_rejected(client, conn):
    token = _token(conn, "YOSEF")
    url = f"/api/shortcut/{token}/expense"
    before = _count(conn)
    for category in ("לא קיימת", "💰 משכורת", "קליניקה", str(_category_id(conn, "משכורת")), "99999"):
        r = client.post(url, json={"amount": 10, "category": category})
        assert r.status_code == 400, category
        assert r.text == "קטגוריה לא מוכרת"
        assert r.headers["content-type"] == PLAIN
    assert _count(conn) == before

    # a numeric id of an expense category is accepted
    r = client.post(url, json={"amount": 10, "category": str(_category_id(conn, "רכב"))})
    assert r.status_code == 200 and r.text.startswith("נשמר ₪10 · רכב")


def test_missing_category_guessed_from_note(client, conn):
    _add(conn, "Yosef", "בריאות", -60, day=date.today() - timedelta(days=40), notes="סופר-פארם")
    token = _token(conn, "KARINA")
    url = f"/api/shortcut/{token}/expense"

    r = client.post(url, json={"amount": 20, "note": "  סופר-פארם  "})
    assert r.status_code == 200, r.text
    assert r.text.split("\n")[0] == "נשמר ₪20 · בריאות"
    row = conn.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT 1").fetchone()
    assert row["category_id"] == _category_id(conn, "בריאות")
    assert row["notes"] == "סופר-פארם"

    # nothing to learn from: the fallback category, marked as a guess
    r = client.post(url, json={"amount": 20, "category": "", "note": "משהו חדש לגמרי " + "x" * 200})
    assert r.status_code == 200, r.text
    assert r.text.split("\n")[0] == "נשמר ₪20 · הוצאות בית (ניחוש)"
    row = conn.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT 1").fetchone()
    assert len(row["notes"]) <= 120


# ─── criterion 7: bad links ────────────────────────────────────────────────

def test_bad_tokens_are_401(client, conn):
    from itsdangerous import URLSafeSerializer

    from app.backend.app.services import shortcut_link
    from app.backend.app.services.auth_middleware import _secret_key

    good = _token(conn, "YOSEF")
    signer = URLSafeSerializer(_secret_key(), salt="shortcut-link")
    tampered = good[:-2] + ("AA" if not good.endswith("AA") else "BB")
    wrong_user = signer.dumps({"u": "YONATAN", "v": 1})
    unknown_user = signer.dumps({"u": "SOMEONE", "v": 1})
    other_salt = URLSafeSerializer(_secret_key(), salt="auth-user").dumps({"u": "YOSEF", "v": 1})

    old = good
    _login(client, "yosef")
    assert client.post("/api/shortcut/rotate", json={}).status_code == 200
    client.get("/logout", follow_redirects=False)
    client.cookies.clear()
    assert shortcut_link.user_from_token(conn, old) is None

    before = _count(conn)
    for token in (tampered, wrong_user, unknown_user, other_salt, old, "nonsense"):
        r = client.get(f"/api/shortcut/{token}/categories")
        assert r.status_code == 401, token
        assert r.text == "הקישור לא תקין" and r.headers["content-type"] == PLAIN
        r = client.post(f"/api/shortcut/{token}/expense", json={"amount": 5, "category": "פנאי"})
        assert r.status_code == 401, token
        assert r.text == "הקישור לא תקין" and r.headers["content-type"] == PLAIN
    assert _count(conn) == before


# ─── criterion 8: rotate and restore ───────────────────────────────────────

def test_rotate_and_restore(client, conn):
    from app.backend.app.services import shortcut_link

    _login(client, "karina")
    old_token = _token(conn, "KARINA")
    old_version = shortcut_link.current_version(conn, "KARINA")
    assert client.get(f"/api/shortcut/{old_token}/categories").status_code == 200

    rotated = client.post("/api/shortcut/rotate", json={})
    assert rotated.status_code == 200, rotated.text
    new = rotated.json()
    assert new["version"] == old_version + 1 and new["token"] != old_token
    assert client.get(f"/api/shortcut/{old_token}/categories").status_code == 401
    assert client.get(f"/api/shortcut/{new['token']}/categories").status_code == 200
    # Yosef's link is untouched by Karina's rotation
    assert client.get(f"/api/shortcut/{_token(conn, 'YOSEF')}/categories").status_code == 200

    for bad in (new["version"], new["version"] + 1, old_version - 1, 0, "1", None, True):
        r = client.post("/api/shortcut/rotate", json={"restore": bad})
        assert r.status_code == 400, bad
    assert client.get(f"/api/shortcut/{new['token']}/categories").status_code == 200

    restored = client.post("/api/shortcut/rotate", json={"restore": old_version})
    assert restored.status_code == 200, restored.text
    assert restored.json() == {"token": old_token, "version": old_version}
    assert client.get(f"/api/shortcut/{old_token}/categories").status_code == 200
    assert client.get(f"/api/shortcut/{new['token']}/categories").status_code == 401


def test_rotate_needs_a_session(client):
    r = client.post("/api/shortcut/rotate", json={}, follow_redirects=False)
    assert r.status_code in (302, 401, 403)


# ─── criterion 10: the token never reaches the access log ──────────────────

def test_access_log_masks_token(authed, conn):
    from app.backend.app.services.logging_service import ShortcutTokenFilter, install_access_log_filter

    install_access_log_filter()
    access = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, ShortcutTokenFilter) for f in access.filters)

    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = Capture()
    old_level = access.level
    access.addHandler(handler)
    access.setLevel(logging.INFO)
    try:
        token = _token(conn, "YOSEF")
        # The shape uvicorn's httptools/h11 protocols log with.
        access.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "POST", f"/api/shortcut/{token}/expense", "1.1", 200)
        access.info(f"GET /api/shortcut/{token}/categories 200")
        access.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", "/finances", "1.1", 200)
    finally:
        access.removeHandler(handler)
        access.setLevel(old_level)

    assert len(records) == 3
    assert all(token not in line for line in records)
    assert '"POST /api/shortcut/***/expense HTTP/1.1" 200' in records[0]
    assert records[1] == "GET /api/shortcut/***/categories 200"
    assert '"GET /finances HTTP/1.1" 200' in records[2]
