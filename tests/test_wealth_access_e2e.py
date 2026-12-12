"""נטו is Yosef's alone: access rules, the auth-enabled HTTP behaviour for everyone else,
the strategy-script bearer token, and the lazy engine import.

The shared `app_client` stands Yosef in for every request (AUTH_ENABLED=0), so the
other logins go through a client with auth genuinely enabled (the recipe of
test_workouts_access_e2e.py).
"""
import importlib
import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from app.backend.app.services.access import can_access_path, can_access_wealth

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PASSWORDS = {
    "yosef": "test-password-yosef",
    "karina": "test-password-karina",
    "tsahala": "test-password-tsahala",
    "yonatan": "test-password-yonatan",
}


# ─── criterion 1: access rules (pure functions) ─────────────────────────────

@pytest.mark.parametrize("path", ["/wealth", "/api/wealth/leaderboard", "/api/wealth/shadow/orders"])
def test_only_yosef_reaches_the_wealth_module(path):
    assert can_access_path("YOSEF", path) is True
    assert can_access_path({"username": "yosef"}, path) is True
    for user in ("KARINA", "TSAHALA", "YONATAN", "SOMEONE_ELSE", None):
        assert can_access_path(user, path) is False, user


def test_can_access_wealth():
    assert can_access_wealth({"username": "YOSEF"}) is True
    assert can_access_wealth("karina") is False
    assert can_access_wealth(None) is False


def test_the_rest_of_the_app_is_unchanged_for_the_household():
    assert can_access_path("KARINA", "/finances") is True
    assert can_access_path("SOMEONE_ELSE", "/wedding/tasks") is True  # unknown users keep full access elsewhere
    assert can_access_path("KARINA", "/renovation") is False


# ─── criterion 4: the engine is not imported at app start ───────────────────

def test_app_import_does_not_load_the_engine(tmp_path):
    env = {
        **os.environ,
        "PYTEST_CURRENT_TEST": "wealth-lazy-import",
        "BUDGET_DB_PATH": str(tmp_path / "lazy.sqlite3"),
        "ALLOWED_HOSTS": "testserver",
    }
    probe = (
        "import sys; import app.backend.app.main; "
        "print(sorted(m for m in ('pandas', 'yfinance', 'pypdf', 'app.backend.app.services.wealth.analytics') "
        "if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", probe], cwd=str(PROJECT_ROOT), env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "[]"


# ─── criterion 2: everyone else over HTTP (auth genuinely enabled) ──────────

@pytest.fixture(scope="module")
def authed(tmp_path_factory):
    """A TestClient with real auth and its own fresh DB, plus that DB's path."""
    keys = (
        "BUDGET_DB_PATH", "AUTH_ENABLED", "USER_PASSWORD_YOSEF", "USER_PASSWORD_KARINA",
        "USER_PASSWORD_TSAHALA", "USER_PASSWORD_YONATAN", "SESSION_SECRET_KEY", "ALLOWED_HOSTS",
    )
    saved_env = {k: os.environ.get(k) for k in keys}

    tmp_db = tmp_path_factory.mktemp("wealth_db") / "budget_wealth_test.sqlite3"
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

    # main.py reads AUTH_ENABLED at import time, so import the app afresh.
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
def authed_db(authed):
    conn = sqlite3.connect(str(authed[1]))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def market(authed_db):
    """The synthetic market in the auth-enabled DB; wiped afterwards."""
    from wealth_seed import seed, wipe

    seed(authed_db, end=date.today())
    yield authed_db
    wipe(authed_db)


def _login(client, username):
    # This module logs in more often than the per-IP limit allows in one window.
    import app.backend.app.routes.auth as auth_routes
    auth_routes._login_attempts.clear()
    r = client.post("/login", data={"username": username, "password": PASSWORDS[username]}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r


def test_karina_is_sent_home_from_the_page_and_refused_by_the_api(client):
    _login(client, "karina")
    page = client.get("/wealth", follow_redirects=False)
    assert page.status_code == 302 and page.headers["location"] == "/"
    assert client.get("/api/wealth/portfolios", follow_redirects=False).status_code == 403
    assert client.get("/api/wealth/timeseries", follow_redirects=False).status_code == 403
    assert client.delete("/api/wealth/portfolios/ibi-spark").status_code == 403
    assert client.post("/api/wealth/provident/entry", json={"date": "2026-01-01", "balance": 1}).status_code == 403


@pytest.mark.parametrize("username, home", [("tsahala", "/renovation"), ("yonatan", "/workouts")])
def test_single_module_logins_are_sent_to_their_module(client, username, home):
    _login(client, username)
    r = client.get("/wealth", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == home
    assert client.get("/api/wealth/leaderboard", follow_redirects=False).status_code == 403


def test_the_more_row_and_links_are_yosefs_only(client):
    _login(client, "karina")
    for path in ("/more", "/finances", "/wedding/tasks"):
        html = client.get(path).text
        assert 'href="/wealth"' not in html, path
        assert "השקעות, אחרי עמלות ומס" not in html, path
    client.get("/logout", follow_redirects=False)

    _login(client, "yosef")
    more = client.get("/more").text
    assert 'href="/wealth"' in more and "השקעות, אחרי עמלות ומס" in more
    page = client.get("/wealth")
    assert page.status_code == 200 and 'id="wealth-root"' in page.text
    assert client.get("/api/wealth/portfolios").status_code == 200


# ─── criterion 9: strategy scripts (bearer token) vs sessions ───────────────

ORDER = {"portfolio_id": "bot", "action": "BUY", "ticker": "VOO", "notional_ils": 10_000}


def _make_bot(client):
    _login(client, "yosef")
    made = client.post("/api/wealth/shadow/portfolios", json={"id": "bot", "name": "Bot", "initial_deposit_ils": 50_000})
    assert made.status_code == 201, made.text
    client.get("/logout", follow_redirects=False)
    client.cookies.clear()


def test_a_valid_token_places_orders_without_a_session(client, market, monkeypatch):
    _make_bot(client)
    monkeypatch.setenv("WEALTH_API_TOKEN", "strategy-secret")
    auth = {"Authorization": "Bearer strategy-secret"}

    order = client.post("/api/wealth/shadow/orders", json=ORDER, headers=auth)
    assert order.status_code == 200, order.text
    assert order.json()["positions"]["VOO"] > 0
    target = client.post("/api/wealth/shadow/target-weights",
                         json={"portfolio_id": "bot", "weights": {"VOO": 0.5}}, headers=auth)
    assert target.status_code == 200, target.text
    made = client.post("/api/wealth/shadow/portfolios", json={"id": "bot-2", "name": "Bot 2"}, headers=auth)
    assert made.status_code == 201

    # The token opens the paper-order routes only, nothing else in the module
    assert client.get("/api/wealth/portfolios", headers=auth, follow_redirects=False).status_code == 302
    assert client.delete("/api/wealth/portfolios/bot", headers=auth, follow_redirects=False).status_code != 200


def test_a_wrong_token_is_rejected(client, market, monkeypatch):
    _make_bot(client)
    monkeypatch.setenv("WEALTH_API_TOKEN", "strategy-secret")
    r = client.post("/api/wealth/shadow/orders", json=ORDER, headers={"Authorization": "Bearer guess"})
    assert r.status_code == 401
    assert market.execute("SELECT COUNT(*) FROM wealth_transactions WHERE portfolio_id = 'bot'").fetchone()[0] == 1


def test_no_token_configured_and_no_session_is_rejected(client, market, monkeypatch):
    _make_bot(client)
    monkeypatch.delenv("WEALTH_API_TOKEN", raising=False)
    assert client.post("/api/wealth/shadow/orders", json=ORDER).status_code == 401
    r = client.post("/api/wealth/shadow/orders", json=ORDER, headers={"Authorization": "Bearer anything"})
    assert r.status_code == 401
    assert client.post("/api/wealth/shadow/portfolios", json={"id": "x", "name": "x"}).status_code == 401


def test_another_session_is_refused_on_the_public_routes(client, market, monkeypatch):
    _make_bot(client)
    monkeypatch.delenv("WEALTH_API_TOKEN", raising=False)
    _login(client, "karina")
    assert client.post("/api/wealth/shadow/orders", json=ORDER).status_code == 403
    assert client.post("/api/wealth/shadow/target-weights",
                       json={"portfolio_id": "bot", "weights": {}}).status_code == 403


def test_yosefs_session_places_orders_with_the_token_set(client, market, monkeypatch):
    _make_bot(client)
    monkeypatch.setenv("WEALTH_API_TOKEN", "strategy-secret")
    _login(client, "yosef")
    r = client.post("/api/wealth/shadow/orders", json=ORDER)
    assert r.status_code == 200, r.text
