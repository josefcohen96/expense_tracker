"""כספים בדפדוף (/finances/flow): the payload, the goal, and the page in a real browser.

The browser part skips itself when Playwright or its Chromium is not installed.
"""
import json
import re
import socket
import threading
import time
from datetime import date

import pytest

from app.backend.app.services import flow

TODAY = date(2026, 12, 21)


@pytest.fixture()
def money(app_client, db_conn):
    """Empty finance tables and a function that adds one row."""
    def clean():
        for table in ("transactions", "recurrence_skips", "recurrences"):
            db_conn.execute(f"DELETE FROM {table}")
        db_conn.execute("DELETE FROM system_settings WHERE key = ?", (flow.GOAL_KEY,))
        db_conn.execute("DELETE FROM categories WHERE name LIKE 'בדיקה%'")
        db_conn.commit()

    def category(name):
        db_conn.execute("INSERT OR IGNORE INTO categories (name) VALUES (?)", (name,))
        return db_conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()[0]

    def user(name):
        return db_conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()[0]

    def add(day, amount, cat="רכב", payer="Yosef", notes=None):
        db_conn.execute("INSERT INTO transactions (date, amount, category_id, user_id, notes) VALUES (?,?,?,?,?)",
                        (day, amount, category(cat), user(payer), notes))
        db_conn.commit()

    def rule(name, amount, due, cat="רכב", frequency="monthly", active=1):
        db_conn.execute(
            "INSERT INTO recurrences (name, amount, category_id, user_id, frequency, next_charge_date, active) "
            "VALUES (?,?,?,?,?,?,?)", (name, amount, category(cat), user("Yosef"), frequency, due, active))
        db_conn.commit()

    clean()
    add.rule = rule
    yield add
    clean()


def build(db_conn, **kw):
    return flow.build(db_conn, today=TODAY, **kw)


def test_months_totals_and_payers(money, db_conn):
    money("2025-12-31", -999)                       # before the 12-month window
    money("2026-10-05", -300, notes="מוסך")
    money("2026-12-02", -100, "פנאי", "Karina")
    money("2026-12-03", -300, notes="דלק")
    money("2026-12-04", -50, notes="דלק")
    money("2026-12-05", 14000, "משכורת")            # not an expense
    money("2026-12-06", -2500, "חסכונות")           # not an expense
    money("2026-12-07", -70, payer="Yonatan")       # not the household
    data = build(db_conn)
    assert [(m["label"], m["total"], m["days"]) for m in data["months"]] == [
        ("אוקטובר", 300, 31), ("נובמבר", 0, 30), ("דצמבר", 450, 31)]
    assert data["start"] == 2 and data["today"] == 21
    car, fun = data["categories"]
    assert (car["name"], car["values"], car["top"][2]) == ("רכב", [300, 0, 350], [["דלק", 350]])
    assert fun["values"] == [0, 0, 100]
    assert [p["values"] for p in data["people"]] == [[300, 0, 350], [0, 0, 100]]
    assert data["months"][2]["biggest"] == {"name": "דלק", "amount": 300}
    assert build(db_conn, month="2026-10")["start"] == 0
    assert build(db_conn, month="nonsense")["start"] == 2


def test_no_rows_still_has_the_current_month(money, db_conn):
    data = build(db_conn)
    assert [m["total"] for m in data["months"]] == [0]
    assert data["categories"] == [] and data["upcoming"] == []


def test_many_categories_are_folded_and_sums_hold(money, db_conn):
    for i in range(12):
        money("2026-12-01", -(100 + i), f"בדיקה {i}")
    data = build(db_conn)
    assert len(data["categories"]) == flow.MAX_BUBBLES
    assert data["categories"][-1]["name"] == flow.OTHER
    assert sum(c["values"][0] for c in data["categories"]) == data["months"][0]["total"]


def test_upcoming(money, db_conn):
    money.rule("ביטוח", 340, "2026-12-28")
    money.rule("חוג", 50, "2026-12-15", frequency="weekly")
    money.rule("משכורת קונטל", 14000, "2027-01-10", "משכורת")
    money.rule("חיסכון", 2500, "2026-12-25", "חסכונות")
    money.rule("בוטל", 90, "2026-12-25", active=0)
    data = build(db_conn)
    assert [(c["name"], c["date"], c["every"], c["income"]) for c in data["upcoming"]] == [
        ("חוג", "22.12", "כל שבוע", False), ("ביטוח", "28.12", "כל חודש", False),
        ("משכורת קונטל", "10.1", "כל חודש", True)]
    assert data["due_this_month"] == 340 + 2 * 50  # the weekly one is due twice


def test_goal(app_client, money, db_conn):
    assert build(db_conn)["goal"] == 18000
    assert app_client.put("/api/statistics/goal", json={"goal": 16500}).json() == {"goal": 16500}
    assert build(db_conn)["goal"] == 16500
    for bad in (0, -5, 10**9, "x"):
        assert app_client.put("/api/statistics/goal", json={"goal": bad}).status_code == 422
    assert build(db_conn)["goal"] == 16500


def test_page_escapes_and_is_linked(app_client, money):
    money(date.today().isoformat(), -10, notes="</script><b>x")
    html = app_client.get("/finances/flow").text
    assert "</script><b>x" not in html
    data = json.loads(re.search(r'id="flow-data">(.*?)</script>', html, re.S).group(1))
    assert data["categories"][0]["top"][-1][0][0] == "</script><b>x"
    assert 'href="/finances/flow"' in app_client.get("/finances").text


@pytest.fixture()
def page(app_client, money):
    pytest.importorskip("playwright.sync_api")
    import uvicorn
    from playwright.sync_api import sync_playwright

    import app.backend.app.main as main_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main_app.app, host="127.0.0.1", port=port, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "uvicorn did not start"
        time.sleep(0.05)
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception as error:  # no browser downloaded on this machine
            server.should_exit = True
            pytest.skip(f"Chromium unavailable: {error}")
        tab = browser.new_page(viewport={"width": 375, "height": 740}, has_touch=True, is_mobile=True)
        tab.errors = []
        tab.on("pageerror", lambda e: tab.errors.append(str(e)))
        tab.url_of = lambda path: f"http://127.0.0.1:{port}{path}"
        yield tab
        browser.close()
    server.should_exit = True
    thread.join(10)


def test_browser_drag_changes_the_month_and_the_goal_is_saved(page, money, db_conn):
    this = date.today().replace(day=1)
    before = date(this.year - (this.month == 1), (this.month - 2) % 12 + 1, 1)
    money(this.isoformat(), -1000, notes="<i>דלק</i>")
    money(before.isoformat(), -20000, "חתונה", "Karina", "אולם")
    page.goto(page.url_of("/finances/flow"))
    number = page.locator("#p1 .big").first
    page.wait_for_function("document.querySelector('#p1 .big').textContent === '₪17,000'")

    touch = page.context.new_cdp_session(page)
    touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 200, "y": 330}]})
    for step in range(1, 11):
        touch.send("Input.dispatchTouchEvent",
                   {"type": "touchMove", "touchPoints": [{"x": 200, "y": 330 + step * 14}]})
        page.wait_for_timeout(16)
    touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_function("document.querySelector('#p1 .big').textContent === '₪2,000'")  # 20,000 over an 18,000 goal
    assert "מעל היעד" in page.inner_text("#p1")

    page.locator("#next").click()
    page.wait_for_function("document.getElementById('name').textContent === 'לאן הלך'")
    page.wait_for_timeout(600)
    page.keyboard.press("ArrowDown")
    page.wait_for_function("document.querySelector('#bubTitle').textContent.endsWith('₪1,000')")
    page.locator("#sea button", has_text="רכב").click()
    assert "<i>דלק</i>" in page.inner_text("#sheet")

    page.locator("#prev").click()
    page.wait_for_function("document.getElementById('name').textContent === 'היעד'")
    page.wait_for_timeout(600)
    page.get_by_role("button", name="שינוי היעד").click()
    page.fill("#goalInput", "21000")
    page.get_by_role("button", name="שמירה").click()
    page.wait_for_function("document.querySelector('#p1 .big').textContent === '₪20,000'")
    assert number.is_visible()
    assert flow.get_goal(db_conn) == 21000

    # The "+" adds an expense without leaving, and comes back to the same page and month
    page.locator("#next").click()
    page.wait_for_function("document.getElementById('name').textContent === 'לאן הלך'")
    page.wait_for_timeout(600)
    page.get_by_role("link", name="הוצאה חדשה").click()
    for key in "250":
        page.locator(f'#quick-add [data-key="{key}"]').click()
    page.locator("#quick-add .qa-chip", has_text="רכב").click()
    page.get_by_role("button", name="שמור הוצאה").click()
    page.wait_for_function("document.querySelector('#bubTitle').textContent.endsWith('₪1,250')")
    assert page.inner_text("#name") == "לאן הלך"
    assert page.inner_text("#qa-toast") == "ההוצאה נשמרה"
    page.locator("#prev").click()
    page.wait_for_function("document.querySelector('#p1 .big').textContent === '₪19,750'")

    assert page.errors == []
    assert page.evaluate("document.documentElement.scrollWidth") == 375
