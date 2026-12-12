"""נטו over HTTP (`/wealth`, `/api/wealth`) through the shared `app_client` (auth off = Yosef).

The session database is shared by the whole suite, so every test that writes
wealth data empties the three wealth_* tables when it is done.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import types
from datetime import date, timedelta

import pandas as pd
import pytest
from wealth_seed import WEALTH_TABLES, seed, wipe

PORTFOLIO_IDS = ("ibi-spark", "harel-gemel", "shadow-momentum", "shadow-trend")
EMPTY_SENTENCE = "עוד אין כאן נתונים. מתחילים בייבוא דוח תנועות מ-IBI או ביתרה של קופת הגמל."
TABLE_FIELDS = {"name", "net_return", "cagr", "alpha_vs_benchmark", "sharpe", "max_drawdown",
                "total_fees_ils", "tax_drag_ils"}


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
def seeded(wealth_db):
    """The synthetic market + four portfolios, ending today (windows below are relative to today)."""
    seed(wealth_db, end=date.today())
    return wealth_db


def _page_data(html: str) -> dict:
    return json.loads(html.split('id="wealth-data">')[1].split("</script>")[0])


def _count(conn, table: str, where: str = "", params: tuple = ()) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table} {where}", params).fetchone()[0]


# -- criterion 3: a fresh module -------------------------------------------------

def test_fresh_module_is_empty_and_renders_the_empty_state(app_client, wealth_db):
    tables = {r[0] for r in wealth_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(WEALTH_TABLES) <= tables
    assert "cpi" not in tables
    assert all(_count(wealth_db, t) == 0 for t in WEALTH_TABLES)

    page = app_client.get("/wealth")
    assert page.status_code == 200
    assert EMPTY_SENTENCE in page.text
    assert '<div class="wealth" id="wealth-root"' in page.text and 'data-empty="true"' in page.text
    assert _page_data(page.text) == {"has_portfolios": False, "has_fx": False}

    body = app_client.get("/api/wealth/timeseries")
    assert body.status_code == 200, body.text
    assert body.json()["series"] == [] and body.json()["warnings"] == []
    assert app_client.get("/api/wealth/leaderboard").json()["rows"] == []
    assert app_client.get("/api/wealth/portfolios").json() == []


def test_yosef_sees_the_module_links(app_client):
    more = app_client.get("/more").text
    assert 'href="/wealth"' in more and "השקעות, אחרי עמלות ומס" in more
    assert 'href="/wealth"' in app_client.get("/finances").text  # navbar + footer


# -- criterion 6: reading a seeded market ----------------------------------------

def test_page_boots_with_portfolios(app_client, seeded):
    page = app_client.get("/wealth")
    assert _page_data(page.text) == {"has_portfolios": True, "has_fx": True}
    assert 'data-empty="false"' in page.text  # the empty-state sentence stays in the markup, hidden


def test_read_endpoints_on_the_seeded_market(app_client, seeded):
    ports = app_client.get("/api/wealth/portfolios").json()
    assert [p["id"] for p in ports] == list(PORTFOLIO_IDS)
    assert {p["portfolio_type"] for p in ports} == {"REAL", "PROVIDENT", "SHADOW"}

    start = (date.today() - timedelta(days=90)).isoformat()
    body = app_client.get("/api/wealth/timeseries",
                          params={"mode": "NET_TAX", "currency": "USD", "start": start}).json()
    ids = [s["id"] for s in body["series"]]
    assert ids[0] == "net-worth" and ids[-1] == "benchmark" and len(ids) == 6
    assert body["series"][0]["name"] == "הכול יחד" and body["series"][-1]["name"] == "S&P 500"
    for line in body["series"]:
        assert line["pct"][0] == 0.0 and line["dates"][0] >= start  # every line rebased to the window
        assert len(line["dates"]) == len(line["pct"]) == len(line["value"]) == len(line["daily_return"])
    assert body["warnings"] == []

    board = app_client.get("/api/wealth/leaderboard", params={"start": start}).json()["rows"]
    assert {r["id"] for r in board} == set(ids)
    for row in board:
        assert TABLE_FIELDS - {"total_fees_ils", "tax_drag_ils"} <= set(row), row["id"]
        if row["id"] != "benchmark":
            assert TABLE_FIELDS <= set(row), row["id"]
    ibi = next(r for r in board if r["id"] == "ibi-spark")
    full = app_client.get("/api/wealth/leaderboard").json()["rows"]
    assert next(r for r in full if r["id"] == "ibi-spark")["total_fees_ils"] > ibi["total_fees_ils"]

    held = app_client.get("/api/wealth/portfolios/ibi-spark/holdings").json()
    assert sum(h["weight"] for h in held["holdings"]) + held["cash_ils"] / held["total_ils"] == pytest.approx(1)
    assert all(h["pnl_net_ils"] <= h["pnl_gross_ils"] for h in held["holdings"])
    assert "FX_SPREAD" in held["fees_by_kind_ils"]
    newest = app_client.get("/api/wealth/portfolios/ibi-spark/transactions", params={"limit": 5}).json()
    assert len(newest) == 5 and newest[0]["timestamp"] >= newest[-1]["timestamp"]

    assert app_client.get("/api/wealth/timeseries", params={"mode": "NOPE"}).status_code == 422
    assert app_client.get("/api/wealth/timeseries", params={"currency": "EUR"}).status_code == 422
    assert app_client.get("/api/wealth/portfolios/nope/holdings").status_code == 400


def test_truth_modes_are_ordered_through_the_api(app_client, seeded):
    boards = {mode: {r["id"]: r for r in app_client.get("/api/wealth/leaderboard", params={"mode": mode}).json()["rows"]}
              for mode in ("GROSS", "NET_FEES", "NET_TAX")}
    for pid in (*PORTFOLIO_IDS, "net-worth"):
        assert boards["GROSS"][pid]["net_return"] > boards["NET_FEES"][pid]["net_return"], pid
        assert boards["NET_TAX"][pid]["value"] <= boards["NET_FEES"][pid]["value"] + 1e-6, pid


def test_an_unpriced_portfolio_is_left_out_with_a_warning(app_client, seeded):
    seeded.execute("DELETE FROM wealth_prices WHERE ticker = 'XLE'")
    seeded.commit()
    body = app_client.get("/api/wealth/timeseries").json()
    assert "ibi-spark" not in [s["id"] for s in body["series"]]
    assert any(w.startswith("ibi-spark:") for w in body["warnings"])


# -- criterion 7: IBI import -----------------------------------------------------

def _ibi_csv(extra: str = "") -> bytes:
    day = (date.today() - timedelta(days=30)).strftime("%d/%m/%Y")
    later = (date.today() - timedelta(days=20)).strftime("%d/%m/%Y")
    text = ("תאריך,סוג פעולה,סימול,כמות,שער,מטבע,עמלה,מס,סכום\n"
            f'{day},הפקדה,,,,שקל,,,"9,000"\n'
            f"{day},קניה,GOOGL,2,200,דולר,5,,\n"
            f"{later},מכירה,GOOGL,1,210,דולר,5,10,\n") + extra
    return text.encode("utf-8-sig")


def test_ibi_import_inserts_once_then_reports_duplicates(app_client, seeded):
    sent = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", _ibi_csv(), "text/csv")},
                           data={"portfolio_id": "ibi-upload"})
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"inserted": 3, "duplicates": 0, "tickers": ["GOOGL"]}
    assert _count(seeded, "wealth_transactions", "WHERE portfolio_id = ?", ("ibi-upload",)) == 3

    again = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", _ibi_csv(), "text/csv")},
                            data={"portfolio_id": "ibi-upload"})
    assert again.status_code == 200
    assert again.json() == {"inserted": 0, "duplicates": 3, "tickers": []}
    assert _count(seeded, "wealth_transactions", "WHERE portfolio_id = ?", ("ibi-upload",)) == 3
    assert app_client.get("/api/wealth/portfolios/ibi-upload/holdings").json()["holdings"][0]["quantity"] == 1


def test_ibi_import_is_all_or_nothing(app_client, seeded):
    day = (date.today() - timedelta(days=10)).strftime("%d/%m/%Y")
    bad = _ibi_csv(f"{day},שורט,VOO,1,600,דולר,,,\n{day},קניה,,1,600,דולר,,,\n")
    before = _count(seeded, "wealth_transactions")
    r = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", bad, "text/csv")},
                        data={"portfolio_id": "ibi-bad"})
    assert r.status_code == 422
    errors = r.json()["detail"]["errors"]
    assert [e.split(":")[0] for e in errors] == ["שורה 5", "שורה 6"]
    assert _count(seeded, "wealth_transactions") == before
    assert _count(seeded, "wealth_portfolios", "WHERE id = ?", ("ibi-bad",)) == 0

    junk = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", b"a,b\n1,2\n", "text/csv")})
    assert junk.status_code == 422 and "missing column" in junk.json()["detail"]["errors"][0]


# -- criterion 8: provident entry --------------------------------------------------

def test_provident_entry_reproduces_the_balance(app_client, seeded):
    before = app_client.get("/api/wealth/portfolios/harel-gemel/holdings").json()["total_ils"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    balance = round(before * 1.01 + 2800, 2)
    entry = app_client.post("/api/wealth/provident/entry",
                            json={"date": tomorrow, "balance": balance, "deposit": 2800})
    assert entry.status_code == 200, entry.text
    assert entry.json()["inserted"] > 0
    after = app_client.get("/api/wealth/portfolios/harel-gemel/holdings").json()["total_ils"]
    assert after == pytest.approx(balance, abs=0.02)
    again = app_client.post("/api/wealth/provident/entry", json={"date": tomorrow, "balance": 1, "deposit": 0})
    assert again.json()["duplicates"] == 1


def test_provident_statement_file_import(app_client, wealth_db):
    statements = json.dumps([
        {"date": "2026-01-30", "balance": 10000},
        {"date": "2026-02-27", "balance": 10600, "deposit": 500, "management_fee": 6, "deposit_fee": 0},
    ]).encode()
    r = app_client.post("/api/wealth/import/provident",
                        files={"file": ("gemel.json", statements, "application/json")},
                        data={"portfolio_id": "gemel-upload"})
    assert r.status_code == 200, r.text
    assert r.json()["tickers"] == ["HAREL.GEMEL"]
    name = wealth_db.execute("SELECT name, portfolio_type FROM wealth_portfolios WHERE id = 'gemel-upload'").fetchone()
    assert tuple(name) == ("גמל הראל", "PROVIDENT")


# -- criterion 9: paper models with a session ------------------------------------------

def test_shadow_flow_with_a_session(app_client, seeded):
    made = app_client.post("/api/wealth/shadow/portfolios",
                           json={"id": "kalman-2", "name": "Kalman 2", "initial_deposit_ils": 80_000})
    assert made.status_code == 201, made.text
    assert made.json()["rows"][0]["action"] == "DEPOSIT"
    assert app_client.post("/api/wealth/shadow/portfolios", json={"id": "kalman-2", "name": "x"}).status_code == 409

    order = app_client.post("/api/wealth/shadow/orders", json={
        "portfolio_id": "kalman-2", "action": "BUY", "ticker": "AVGO", "notional_ils": 30_000})
    assert order.status_code == 200, order.text
    assert order.json()["positions"]["AVGO"] > 0 and order.json()["cash_ils"] < 80_000

    target = app_client.post("/api/wealth/shadow/target-weights", json={
        "portfolio_id": "kalman-2", "weights": {"VOO": 0.6, "AVGO": 0.2}})
    assert target.status_code == 200, target.text
    assert "VOO" in target.json()["positions"]
    assert "kalman-2" in [s["id"] for s in app_client.get("/api/wealth/timeseries").json()["series"]]

    assert app_client.post("/api/wealth/shadow/orders", json={
        "portfolio_id": "nope", "action": "BUY", "ticker": "VOO", "quantity": 1}).status_code == 404
    real = app_client.post("/api/wealth/shadow/orders", json={
        "portfolio_id": "ibi-spark", "action": "BUY", "ticker": "VOO", "quantity": 1})
    assert real.status_code == 400 and "not a shadow" in real.json()["detail"]
    broke = app_client.post("/api/wealth/shadow/orders", json={
        "portfolio_id": "kalman-2", "action": "BUY", "ticker": "VOO", "quantity": 100_000})
    assert broke.status_code == 400
    assert app_client.post("/api/wealth/shadow/orders", json={
        "portfolio_id": "kalman-2", "action": "BUY", "quantity": 1}).status_code == 422


def test_a_failed_opening_deposit_leaves_no_portfolio(app_client, wealth_db):
    r = app_client.post("/api/wealth/shadow/portfolios",
                        json={"id": "no-fx", "name": "בלי שער", "initial_deposit_ils": 1000})
    assert r.status_code == 400  # no USD/ILS close cached yet
    assert _count(wealth_db, "wealth_portfolios") == 0


def test_bearer_token_for_strategy_scripts(app_client, seeded, monkeypatch):
    app_client.post("/api/wealth/shadow/portfolios", json={"id": "bot", "name": "Bot", "initial_deposit_ils": 50_000})
    order = {"portfolio_id": "bot", "action": "BUY", "ticker": "VOO", "notional_ils": 10_000}

    monkeypatch.setenv("WEALTH_API_TOKEN", "strategy-secret")
    ok = app_client.post("/api/wealth/shadow/orders", json=order,
                         headers={"Authorization": "Bearer strategy-secret"})
    assert ok.status_code == 200, ok.text
    wrong = app_client.post("/api/wealth/shadow/orders", json=order, headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401


# -- criterion 10: deleting a portfolio ---------------------------------------------

def test_delete_removes_the_portfolio_and_only_its_rows(app_client, seeded):
    others = {pid: _count(seeded, "wealth_transactions", "WHERE portfolio_id = ?", (pid,))
              for pid in PORTFOLIO_IDS if pid != "shadow-trend"}
    own = _count(seeded, "wealth_transactions", "WHERE portfolio_id = ?", ("shadow-trend",))
    prices = _count(seeded, "wealth_prices")

    r = app_client.delete("/api/wealth/portfolios/shadow-trend")
    assert r.status_code == 200
    assert r.json() == {"deleted_rows": own} and own > 0
    assert _count(seeded, "wealth_portfolios", "WHERE id = ?", ("shadow-trend",)) == 0
    assert _count(seeded, "wealth_transactions", "WHERE portfolio_id = ?", ("shadow-trend",)) == 0
    for pid, count in others.items():
        assert _count(seeded, "wealth_transactions", "WHERE portfolio_id = ?", (pid,)) == count
    assert _count(seeded, "wealth_prices") == prices
    assert app_client.delete("/api/wealth/portfolios/shadow-trend").status_code == 404


# -- market refresh: the route and the 23:30 job -----------------------------------------

def _stub_yfinance(monkeypatch, fail: bool = False) -> list:
    calls = []

    def download(ticker, start, end, **_):
        if fail:
            raise ConnectionError("no network")
        calls.append(ticker)
        index = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1))
        return pd.DataFrame({"Close": [10.0] * len(index)}, index=index)

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    return calls


def test_market_refresh_route(app_client, seeded, monkeypatch):
    calls = _stub_yfinance(monkeypatch)
    r = app_client.post("/api/wealth/market/refresh")
    assert r.status_code == 200, r.text
    assert {"^GSPC", "USDILS=X", "VOO"} <= set(r.json()["written"])
    assert "HAREL.GEMEL" not in r.json()["written"]  # a provident NAV is implied, never downloaded
    assert "^GSPC" in calls or r.json()["written"]["^GSPC"] == 0

    _stub_yfinance(monkeypatch, fail=True)
    seeded.execute("DELETE FROM wealth_prices WHERE ticker = '^GSPC'")
    seeded.commit()
    failed = app_client.post("/api/wealth/market/refresh", json={})
    assert failed.status_code == 502 and "רענון השערים נכשל" in failed.json()["detail"]


def test_nightly_refresh_job(app_client, wealth_db, monkeypatch):
    from app.backend.app.services.cron_service import CronService

    calls = _stub_yfinance(monkeypatch)
    assert CronService._run_wealth_refresh() is None  # an empty ledger: nothing to do
    assert calls == []

    seed(wealth_db, end=date.today() - timedelta(days=7))
    assert CronService._run_wealth_refresh() > 0
    assert "^GSPC" in calls

    _stub_yfinance(monkeypatch, fail=True)
    wealth_db.execute("DELETE FROM wealth_prices WHERE ticker = '^GSPC'")
    wealth_db.commit()
    assert CronService._run_wealth_refresh() is None  # logged, never raised


# -- first run: an empty database ----------------------------------------------------

def test_first_ibi_import_fetches_the_dollar_rate(app_client, wealth_db, monkeypatch):
    calls = []

    def download(ticker, start, end, **_):
        calls.append((ticker, start))
        index = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1))
        return pd.DataFrame({"Close": [3.6] * len(index)}, index=index)

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    r = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", _ibi_csv(), "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["inserted"] == 3
    earliest = date.today() - timedelta(days=30)
    assert ("USDILS=X", (earliest - timedelta(days=7)).isoformat()) in calls
    buy = wealth_db.execute("SELECT fx_rate_usd_ils FROM wealth_transactions WHERE action = 'BUY'").fetchone()
    assert buy[0] == pytest.approx(3.6)


def test_first_ibi_import_without_a_dollar_rate_writes_nothing(app_client, wealth_db, monkeypatch):
    _stub_yfinance(monkeypatch, fail=True)
    r = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", _ibi_csv(), "text/csv")})
    assert r.status_code == 502
    assert r.json()["detail"] == "לא הצלחתי להביא שער דולר לתאריכי הקובץ. נסו שוב מאוחר יותר."
    assert all(_count(wealth_db, t) == 0 for t in WEALTH_TABLES)


def test_a_file_with_its_own_rate_needs_no_fetch(app_client, wealth_db, monkeypatch):
    _stub_yfinance(monkeypatch, fail=True)
    day = (date.today() - timedelta(days=30)).strftime("%d/%m/%Y")
    csv = ("תאריך,סוג פעולה,סימול,כמות,שער,מטבע,שער דולר,סכום\n"
           f"{day},הפקדה,,,,שקל,3.7,5000\n"
           f"{day},קניה,VOO,2,500,דולר,3.7,\n").encode("utf-8-sig")
    r = app_client.post("/api/wealth/import/ibi", files={"file": ("ibi.csv", csv, "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["inserted"] == 2


def test_a_provident_fund_works_before_any_dollar_rate(app_client, wealth_db):
    day = (date.today() - timedelta(days=10)).isoformat()
    r = app_client.post("/api/wealth/provident/entry", json={"date": day, "balance": 10_000})
    assert r.status_code == 200, r.text
    assert _count(wealth_db, "wealth_prices", "WHERE ticker = 'USDILS=X'") == 0

    held = app_client.get("/api/wealth/portfolios/harel-gemel/holdings")
    assert held.status_code == 200, held.text
    assert held.json()["fx"] is None
    assert held.json()["total_ils"] == pytest.approx(10_000, abs=0.02)

    series = app_client.get("/api/wealth/timeseries")
    assert series.status_code == 200, series.text
    body = series.json()
    assert [s["id"] for s in body["series"]] == ["net-worth", "harel-gemel"]  # no benchmark without prices
    assert body["has_fx"] is False and body["warnings"] == []
    assert body["series"][1]["value"][-1] == pytest.approx(10_000, abs=0.02)
    board = app_client.get("/api/wealth/leaderboard")
    assert board.status_code == 200
    assert {r["id"] for r in board.json()["rows"]} == {"net-worth", "harel-gemel"}

    for path in ("/api/wealth/timeseries", "/api/wealth/leaderboard"):
        usd = app_client.get(path, params={"currency": "USD"})
        assert usd.status_code == 400
        assert usd.json()["detail"] == "אין שער דולר שמור. נסו רענון שערים."
    assert _page_data(app_client.get("/wealth").text) == {"has_portfolios": True, "has_fx": False}
