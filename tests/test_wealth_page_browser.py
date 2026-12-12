"""נטו in a real browser (criterion 11): the synthetic market at 375 px and 1440 px.

Opens /wealth in headless Chromium (Playwright) against the app served by uvicorn on a free
port, with the shared test DB (auth off = Yosef). Skips itself when Playwright or its
Chromium is not installed, like the other browser suites.
"""
import os
import re
import socket
import sqlite3
import threading
import time
from datetime import date

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright  # noqa: E402
from wealth_seed import seed, wipe  # noqa: E402

VIEWPORTS = {
    "phone": {"width": 375, "height": 812},
    "desktop": {"width": 1440, "height": 900},
}
IGNORED = ("favicon", "cdn.jsdelivr.net", "cdn.tailwindcss.com")
TIMEOUT = 20_000


# ----------------------------------------------------------------------------- fixtures

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live_server(app_client):
    """The same app (and temp DB) the TestClient uses, served over HTTP for the browser."""
    import uvicorn

    import app.backend.app.main as main_app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(main_app.app, host="127.0.0.1", port=port, log_level="warning", log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline or not thread.is_alive():
            pytest.fail("uvicorn did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch()
        except Exception as error:  # no browser downloaded on this machine
            pytest.skip(f"Chromium unavailable: {error}")
        yield chromium
        chromium.close()


@pytest.fixture()
def wealth_db(app_client, temp_db_path):
    conn = sqlite3.connect(str(temp_db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    wipe(conn)
    try:
        yield conn
    finally:
        wipe(conn)
        conn.close()


@pytest.fixture()
def market(wealth_db):
    seed(wealth_db, end=date.today())
    return wealth_db


def _open(browser, live_server, viewport):
    context = browser.new_context(viewport=VIEWPORTS[viewport], locale="he-IL")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def on_console(msg):
        if msg.type != "error":
            return
        url = (msg.location or {}).get("url", "")
        if any(token in msg.text or token in url for token in IGNORED):
            return
        errors.append(f"{msg.text} ({url})")

    page.on("console", on_console)
    response = page.goto(f"{live_server}/wealth", wait_until="load")
    assert response is not None and response.status == 200
    return context, page, errors


def _text(page, selector):
    return page.locator(selector).first.inner_text().strip()


def _changes(page, selector, before):
    """Wait until the element's text differs from `before`; return the new text."""
    page.wait_for_function(
        "([sel, old]) => { const el = document.querySelector(sel); return el && el.innerText.trim() !== old; }",
        arg=[selector, before], timeout=TIMEOUT,
    )
    return _text(page, selector)


# ----------------------------------------------------------------------------- the tests

@pytest.mark.parametrize("viewport", list(VIEWPORTS))
def test_the_page_on_the_synthetic_market(browser, live_server, market, viewport):
    context, page, errors = _open(browser, live_server, viewport)
    try:
        expect(page.locator("[data-step='GROSS'] .wl-step-value")).to_have_text(re.compile(r"%"), timeout=TIMEOUT)

        # The strip: three returns, the current mode at full strength.
        steps = page.locator("[data-step]")
        expect(steps).to_have_count(3)
        for i in range(3):
            assert re.search(r"[+−]?\d+\.\d%", steps.nth(i).locator(".wl-step-value").inner_text())
        expect(page.locator("[data-step='NET_FEES']")).not_to_have_class(re.compile("is-dim"))

        worth = _text(page, "[data-worth]")
        assert worth.startswith("₪")

        # מטבע: dollars
        page.locator("[data-control='currency'] [data-value='USD']").click()
        worth_usd = _changes(page, "[data-worth]", worth)
        assert worth_usd.startswith("$")

        # מצב אמת: after fees and tax
        page.locator("[data-control='mode'] [data-value='NET_TAX']").click()
        _changes(page, "[data-worth]", worth_usd)
        expect(page.locator("[data-step='NET_TAX']")).not_to_have_class(re.compile("is-dim"))
        expect(page.locator("[data-step='NET_FEES']")).to_have_class(re.compile("is-dim"))

        # טווח: three months — every reading restarts from the window
        pill_value = ".wl-pill[data-line-id='net-worth'] .wl-pill-value"
        before = _text(page, pill_value)
        page.locator("[data-control='range'] [data-value='M3']").click()
        _changes(page, pill_value, before)
        page.locator("[data-control='range'] [data-value='CUSTOM']").click()
        expect(page.locator("[data-custom-dates]")).to_be_visible()
        page.locator("[data-control='range'] [data-value='ALL']").click()
        expect(page.locator("[data-custom-dates]")).to_be_hidden()
        page.wait_for_function("() => document.querySelector('[data-control=range] [data-value=ALL]')"
                               ".getAttribute('aria-checked') === 'true'")

        # A pill hides and shows its line
        visible = ("id => { const c = Chart.getChart(document.getElementById('wealth-chart'));"
                   " const i = c.data.datasets.findIndex(d => d.lineId === id); return c.isDatasetVisible(i); }")
        pill = page.locator(".wl-pill[data-line-id='shadow-trend']")
        expect(pill).to_have_attribute("aria-pressed", "true", timeout=TIMEOUT)
        assert page.evaluate(visible, "shadow-trend") is True
        pill.click()
        expect(pill).to_have_attribute("aria-pressed", "false")
        assert page.evaluate(visible, "shadow-trend") is False
        pill.click()
        expect(pill).to_have_attribute("aria-pressed", "true")
        assert page.evaluate(visible, "shadow-trend") is True

        # A header tap re-sorts the table
        first_row = "[data-board] tbody tr:first-child"

        def first_id():
            return page.locator(first_row).get_attribute("data-row-id")

        top = first_id()
        page.locator("[data-sort='net_return']").click()
        expect(page.locator("[data-board] th[aria-sort='ascending']")).to_have_count(1)
        assert first_id() != top
        page.locator("[data-sort='max_drawdown']").click()
        expect(page.locator("[data-board] th[aria-sort='descending'] [data-sort='max_drawdown']")).to_have_count(1)

        # A row tap opens that portfolio inside block 5
        page.locator("[data-open='shadow-momentum']").click()
        expect(page.locator("[data-tab-id='shadow-momentum']")).to_have_attribute("aria-selected", "true")
        expect(page.locator("[data-dive] .wl-holdings")).to_be_visible(timeout=TIMEOUT)

        # Sliders move "החלוקה שלך"
        mine = "[data-whatif-row='mine'] td"
        before = _text(page, mine)
        page.locator("[data-weight-id='shadow-momentum']").fill("100")
        _changes(page, mine, before)

        if viewport == "phone":
            widths = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            assert widths[0] <= widths[1], widths
        assert errors == [], errors
    finally:
        context.close()


def test_the_empty_state(browser, live_server, wealth_db):
    context, page, errors = _open(browser, live_server, "phone")
    try:
        root = page.locator("#wealth-root")
        expect(root).to_have_attribute("data-empty", "true")
        expect(page.get_by_text("עוד אין כאן נתונים. מתחילים בדוח החודשי של IBI או ביתרה של קופת הגמל.")).to_be_visible()
        for label in ("דוח חודשי מ-IBI (PDF)", "קובץ תנועות (CSV / Excel)", "דוח קופת גמל", "תיק נייר חדש"):
            expect(page.get_by_role("button", name=label, exact=True)).to_be_visible()
        expect(page.locator("[data-strip]")).to_be_hidden()
        expect(page.locator(".wl-bar")).to_be_hidden()
        page.get_by_role("button", name="תיק נייר חדש", exact=True).click()
        expect(page.locator("[data-form='shadow']")).to_be_visible()
        widths = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert widths[0] <= widths[1], widths
        assert errors == [], errors
    finally:
        context.close()


def test_delete_waits_for_the_undo_window(browser, live_server, market):
    context, page, errors = _open(browser, live_server, "desktop")
    try:
        deletes = []
        page.on("request", lambda r: r.method == "DELETE" and deletes.append(r.url))
        page.locator("[data-tab-id='shadow-trend']").click()
        delete = page.locator("[data-delete='shadow-trend']")
        expect(delete).to_be_visible(timeout=TIMEOUT)

        delete.click()
        toast = page.locator("#qa-toast")
        expect(toast).to_contain_text("התיק יימחק")
        toast.get_by_role("button", name="בטל").click()
        page.wait_for_timeout(6_500)
        assert deletes == []
        assert market.execute("SELECT COUNT(*) FROM wealth_portfolios WHERE id = 'shadow-trend'").fetchone()[0] == 1

        delete.click()
        page.wait_for_timeout(1_000)
        assert deletes == []  # nothing is sent while the toast can still undo it
        expect(page.locator("[data-tab-id='shadow-trend']")).to_have_count(0, timeout=TIMEOUT)
        assert len(deletes) == 1
        assert market.execute("SELECT COUNT(*) FROM wealth_portfolios WHERE id = 'shadow-trend'").fetchone()[0] == 0
        assert errors == [], errors
    finally:
        context.close()


def test_the_monthly_pdf_statement_upload(browser, live_server, market):
    """The PDF button posts the file, then shows what was read and what had to be estimated."""
    import json

    context, page, errors = _open(browser, live_server, "phone")
    try:
        reply = {"statements": [{
            "filename": "ibi.pdf", "statement_date": "2026-10-30", "placement": "latest", "refreshed": False,
            "total_ils": 8448.4, "opening": False, "holdings": 3, "inserted": 5, "dividends": 1, "fees": 1,
            "estimated": [{"kind": "BUY", "ticker": "KO", "quantity": 1},
                          {"kind": "SELL", "ticker": "ZS", "quantity": 3},
                          {"kind": "DEPOSIT", "amount_ils": 226.29}],
            "reclosed": None,
            "unparsed": ["20/10/26 500.00 5.00 -229.40 6200.00 1.00 KO US 11110001 19/10/26"],
        }], "failed": []}
        posted = []

        def fulfil(route):
            posted.append(route.request.post_data_buffer or b"")
            route.fulfill(status=200, content_type="application/json", body=json.dumps(reply))

        page.route("**/api/wealth/import/ibi-statement", fulfil)
        page.route("**/api/wealth/market/refresh", lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"written": {}}'))
        button = page.get_by_role("button", name="דוח חודשי מ-IBI (PDF)", exact=True)
        expect(button).to_be_visible(timeout=TIMEOUT)
        with page.expect_file_chooser() as chooser:
            button.click()
        chooser.value.set_files({"name": "ibi.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 test"})

        panel = page.locator("[data-statement-result]")
        expect(panel).to_be_visible(timeout=TIMEOUT)
        expect(panel).to_contain_text("דיבידנדים")
        expect(panel).to_contain_text("קנייה משוערת")
        expect(panel).to_contain_text("מכירה משוערת")
        expect(panel).to_contain_text("הפקדה משוערת")
        expect(panel).to_contain_text("שורות שלא זוהו")
        expect(page.locator("#qa-toast")).to_contain_text("הדוח של 30/10/2026 נקלט")
        assert posted and b"ibi.pdf" in posted[0]

        # The next action clears the panel
        page.get_by_role("button", name="תיק נייר חדש", exact=True).click()
        expect(panel).to_be_hidden()
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.parametrize("viewport", ["phone", "desktop"])
def test_two_statements_at_once(browser, live_server, market, viewport):
    """Several PDFs in one pick: one request, one dated block per statement, one toast, failures last."""
    import json

    context, page, errors = _open(browser, live_server, viewport)
    try:
        def block(day, placement, **extra):
            base = {"filename": f"{day}.pdf", "statement_date": day, "placement": placement, "refreshed": False,
                    "opening": placement in ("opening", "start"), "total_ils": 8000.0, "holdings": 3,
                    "inserted": 4, "dividends": 0, "fees": 0, "estimated": [], "reclosed": None, "unparsed": []}
            base.update(extra)
            return base

        reply = {"statements": [block("2026-08-31", "start", reclosed="2026-10-30"),
                                block("2026-09-30", "between", dividends=2, fees=1, reclosed="2026-10-30",
                                      estimated=[{"kind": "DEPOSIT", "amount_ils": 12.5}])],
                 "failed": [{"filename": "notes.pdf", "detail": "לא זיהיתי דוח חודשי של IBI בקובץ"}]}
        posted = []

        def fulfil(route):
            posted.append(route.request.post_data_buffer or b"")
            route.fulfill(status=200, content_type="application/json", body=json.dumps(reply))

        page.route("**/api/wealth/import/ibi-statement", fulfil)
        page.route("**/api/wealth/market/refresh", lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"written": {}}'))
        expect(page.get_by_text("אפשר לבחור כמה דוחות יחד, גם ישנים")).to_be_visible(timeout=TIMEOUT)
        button = page.get_by_role("button", name="דוח חודשי מ-IBI (PDF)", exact=True)
        with page.expect_file_chooser() as chooser:
            button.click()
        assert chooser.value.is_multiple()
        chooser.value.set_files([
            {"name": "sep.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 sep"},
            {"name": "aug.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 aug"},
        ])

        panel = page.locator("[data-statement-result]")
        expect(panel).to_be_visible(timeout=TIMEOUT)
        blocks = panel.locator(".wl-statement")
        expect(blocks).to_have_count(2)
        expect(blocks.nth(0)).to_contain_text("ההיסטוריה מתחילה עכשיו ב-")
        expect(blocks.nth(0)).to_contain_text("31/08/2026")
        expect(blocks.nth(1)).to_contain_text("שובץ בין הדוחות")
        expect(blocks.nth(1)).to_contain_text("30/09/2026")
        expect(blocks.nth(1)).to_contain_text("הפקדה משוערת")
        expect(panel.locator(".wl-failed")).to_contain_text("notes.pdf")
        expect(page.locator("#qa-toast")).to_contain_text("נקלטו 2 דוחות")
        assert len(posted) == 1 and b"sep.pdf" in posted[0] and b"aug.pdf" in posted[0]
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.parametrize("viewport", ["phone", "desktop"])
def test_hovering_the_chart_shows_the_lines_and_the_gaps_between_them(browser, live_server, market, viewport):
    context, page, errors = _open(browser, live_server, viewport)
    try:
        expect(page.locator("[data-step='GROSS'] .wl-step-value")).to_have_text(re.compile(r"%"), timeout=TIMEOUT)
        tip = page.locator(".wl-chart .wl-tip")
        expect(tip).to_be_hidden()
        canvas = page.locator("#wealth-chart")
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.7, box["y"] + box["height"] * 0.5)
        expect(tip).to_be_visible(timeout=TIMEOUT)

        rows = tip.locator(".wl-tip-row")
        assert rows.count() >= 2
        expect(tip.locator(".wl-tip-gap")).to_have_count(rows.count() - 1)  # one gap between each two neighbours
        assert re.fullmatch(r"\d{2}/\d{2}/\d{4}", _text(page, ".wl-tip-date"))
        assert "פער" in tip.locator(".wl-tip-gap").first.inner_text()
        # It stays inside the chart, and beside the hovered day rather than over it.
        tip_box, chart_box = tip.bounding_box(), page.locator(".wl-chart").bounding_box()
        assert tip_box["x"] >= chart_box["x"] - 1
        assert tip_box["x"] + tip_box["width"] <= chart_box["x"] + chart_box["width"] + 1
        shot = os.environ.get("WEALTH_TIP_SHOTS")
        if shot:
            page.screenshot(path=os.path.join(shot, f"tip-{viewport}.png"))

        # A hidden line leaves the tooltip with it.
        before = rows.count()
        page.locator(".wl-pill").first.click()
        page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.5)
        expect(rows).to_have_count(before - 1, timeout=TIMEOUT)

        page.mouse.move(2, 2)
        expect(tip).to_be_hidden(timeout=TIMEOUT)
        assert errors == [], errors
    finally:
        context.close()
