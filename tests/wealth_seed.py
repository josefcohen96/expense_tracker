"""Test helper (never imported by the app): a synthetic market and four simulated portfolios for נטו.

Ported from wealth-terminal's `seed_data.py`. Creates two years of: an IBI
self-directed portfolio (VOO, TSM, AVGO, GOOGL, XLE), a Harel provident fund
with monthly deposits and fees, and two shadow strategies, all deterministic
and offline. The app keeps no CPI table, so the simulations run with cpi=None.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import date

import numpy as np
import pandas as pd

from app.backend.app.services.wealth.broker import (
    PaperAccount,
    provident_account,
    provident_deposit,
    provident_management_fee,
)
from app.backend.app.services.wealth.config import (
    BENCHMARK_TICKER,
    FX_TICKER,
    IBI_COSTS,
    SHADOW_COSTS,
    TAX_DEFERRED,
    TAXABLE,
    TRADING_DAYS,
    ProvidentFees,
)
from app.backend.app.services.wealth.ledger import ensure_portfolio, insert_txns
from app.backend.app.services.wealth.market import store_prices

STOCKS = ["VOO", "TSM", "AVGO", "GOOGL", "XLE"]
FUND_TICKER = "HAREL.GEMEL"
WARMUP_DAYS = 130  # history before the first trade, for the strategies' signals
WEALTH_TABLES = ("wealth_transactions", "wealth_portfolios", "wealth_prices")  # children first

# ticker: (start price, beta to the market, idiosyncratic vol p.a., extra drift p.a.)
_SPEC = {
    "TSM": (170.0, 1.25, 0.24, 0.06),
    "AVGO": (160.0, 1.35, 0.26, 0.08),
    "GOOGL": (165.0, 1.10, 0.20, 0.03),
    "XLE": (90.0, 0.60, 0.18, -0.02),
}


def wipe(conn: sqlite3.Connection) -> None:
    """Empty the three wealth_* tables (the session test database is shared)."""
    for table in WEALTH_TABLES:
        conn.execute(f"DELETE FROM {table}")
    conn.commit()


def _level(start: float, returns: np.ndarray) -> np.ndarray:
    path = np.cumprod(1.0 + returns)
    return start * path / path[0]


def synthetic_market(end: date, years: float = 2.0, seed: int = 11) -> pd.DataFrame:
    """Correlated daily closes for the benchmark, the five stocks, USD/ILS and the fund NAV."""
    rng = np.random.default_rng(seed)
    index = pd.bdate_range(end=pd.Timestamp(end), periods=int(years * 261) + WARMUP_DAYS)
    n, dt = len(index), math.sqrt(1 / TRADING_DAYS)
    market = rng.normal(0.11 / TRADING_DAYS, 0.16 * dt, n)
    out = {BENCHMARK_TICKER: _level(5300.0, market)}
    out["VOO"] = out[BENCHMARK_TICKER] * 0.0919
    for ticker, (start, beta, idio, drift) in _SPEC.items():
        out[ticker] = _level(start, beta * market + rng.normal(drift / TRADING_DAYS, idio * dt, n))
    out[FX_TICKER] = _level(3.70, -0.15 * market + rng.normal(0.0, 0.07 * dt, n))
    out[FUND_TICKER] = synthetic_fund_nav(index, market, rng)
    return pd.DataFrame(out, index=index)


def synthetic_fund_nav(index: pd.DatetimeIndex, market: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    dt = math.sqrt(1 / TRADING_DAYS)
    return _level(100.0, 0.45 * market + rng.normal(0.02 / TRADING_DAYS, 0.03 * dt, len(index)))


def _month_starts(index: pd.DatetimeIndex) -> list[pd.Timestamp]:
    marks = pd.Series(index, index=index)
    return [index[0], *marks.groupby([index.year, index.month]).first().iloc[1:]]


def _month_ends(index: pd.DatetimeIndex) -> list[pd.Timestamp]:
    marks = pd.Series(index, index=index)
    ends = list(marks.groupby([index.year, index.month]).last())
    last = index[-1]
    if (last + pd.offsets.BDay(1)).month == last.month:  # the final month is still running
        ends = ends[:-1]
    return ends


def _at(day: pd.Timestamp, hour: int = 16) -> pd.Timestamp:
    return day + pd.Timedelta(hours=hour)


def simulate_ibi(prices: pd.DataFrame) -> PaperAccount:
    acct = PaperAccount("ibi-spark", "REAL", IBI_COSTS, TAXABLE, None)
    index = prices.index
    targets = {"VOO": 0.40, "TSM": 0.15, "AVGO": 0.15, "GOOGL": 0.15, "XLE": 0.15}

    def buy_with(day, ticker: str, budget: float) -> None:
        fx, px = prices.at[day, FX_TICKER], prices.at[day, ticker]
        acct.buy(_at(day), ticker, acct.affordable_quantity(budget, px, "USD", fx), px, "USD", fx)

    def sell(day, ticker: str, quantity: float) -> None:
        acct.sell(_at(day), ticker, quantity, prices.at[day, ticker], "USD", prices.at[day, FX_TICKER])

    for i, day in enumerate(_month_starts(index)):
        fx = prices.at[day, FX_TICKER]
        row = prices.loc[day].to_dict()
        acct.deposit(_at(day, 9), 60_000.0 if i == 0 else 6_000.0, fx)
        if i == 0:
            for ticker, weight in targets.items():
                buy_with(day, ticker, weight * 60_000.0)
        if i == 9:  # trim the TSM winner
            sell(day, "TSM", math.floor(acct.positions.get("TSM", 0) / 2))
        if i == 14:  # raise cash and take 10,000 out
            sell(day, "VOO", math.ceil(11_000.0 / (row["VOO"] * fx)))
            acct.withdraw(_at(day, 17), min(10_000.0, acct.cash_ils), fx)
        if i == 18:  # leave energy, lean into GOOGL
            sell(day, "XLE", acct.positions.get("XLE", 0))
            targets = {"VOO": 0.40, "TSM": 0.15, "AVGO": 0.15, "GOOGL": 0.30}
        if i > 0:
            equity = acct.equity_ils(row, fx)
            weight_now = {t: acct.positions.get(t, 0) * row[t] * fx / equity for t in targets}
            buy_with(day, max(targets, key=lambda t: targets[t] - weight_now[t]), acct.cash_ils)
        if i % 3 == 2:  # quarterly distributions, paid mid-month
            pay_day = index[min(index.get_loc(day) + 10, len(index) - 1)]
            for ticker, rate in (("VOO", 0.0033), ("XLE", 0.008)):
                acct.dividend(_at(pay_day), ticker, prices.at[pay_day, ticker] * rate, "USD",
                              prices.at[pay_day, FX_TICKER])
    return acct


def simulate_harel(prices: pd.DataFrame, fees: ProvidentFees | None = None) -> PaperAccount:
    fees = fees or ProvidentFees()
    acct = provident_account("harel-gemel", TAX_DEFERRED)
    index = prices.index
    events = [(day, "deposit") for day in _month_starts(index)] + [(day, "fee") for day in _month_ends(index)]
    first = index[0]
    for day, kind in sorted(events, key=lambda e: (e[0], e[1] == "fee")):
        nav, fx = prices.at[day, FUND_TICKER], prices.at[day, FX_TICKER]
        if kind == "deposit":
            provident_deposit(acct, _at(day, 9), 120_000.0 if day == first else 2_800.0, FUND_TICKER, nav, fx, fees)
        else:
            provident_management_fee(acct, _at(day, 18), FUND_TICKER, nav, fx, fees)
    return acct


def simulate_momentum(prices: pd.DataFrame, history: pd.DataFrame) -> PaperAccount:
    """Monthly rotation into the two strongest names by trailing 3-month return."""
    acct = PaperAccount("shadow-momentum", "SHADOW", SHADOW_COSTS, TAXABLE, None)
    trailing = history[STOCKS].pct_change(63)
    for i, day in enumerate(_month_starts(prices.index)):
        fx = prices.at[day, FX_TICKER]
        if i == 0:
            acct.deposit(_at(day, 9), 100_000.0, fx)
        top = trailing.loc[day].nlargest(2).index
        acct.rebalance(_at(day), {t: 0.49 for t in top}, prices.loc[day, STOCKS].to_dict(), fx,
                       {t: "USD" for t in STOCKS})
    return acct


def simulate_trend(prices: pd.DataFrame, history: pd.DataFrame) -> PaperAccount:
    """Weekly trend filter: hold VOO while it trades above its smoothed level, otherwise cash."""
    acct = PaperAccount("shadow-trend", "SHADOW", SHADOW_COSTS, TAXABLE, None)
    smooth = history["VOO"].ewm(span=100, adjust=False).mean()
    index = prices.index
    weeks = pd.Series(index, index=index).groupby([index.isocalendar().year, index.isocalendar().week]).first()
    for i, day in enumerate(sorted(weeks)):
        fx = prices.at[day, FX_TICKER]
        if i == 0:
            acct.deposit(_at(day, 9), 100_000.0, fx)
        weights = {"VOO": 0.98} if prices.at[day, "VOO"] > smooth.at[day] else {}
        acct.rebalance(_at(day), weights, {"VOO": prices.at[day, "VOO"]}, fx, {"VOO": "USD"})
    return acct


PORTFOLIOS = [
    ("ibi-spark", "תיק IBI", "REAL", "Self-directed US equities at IBI"),
    ("harel-gemel", "גמל הראל", "PROVIDENT", "Provident fund, monthly deposits"),
    ("shadow-momentum", "ML Momentum Rotation", "SHADOW", "Top-2 by trailing 3-month return, monthly"),
    ("shadow-trend", "Kalman Trend Filter", "SHADOW", "VOO above its smoothed level, else cash"),
]


def seed(conn: sqlite3.Connection, end: date | None = None, years: float = 2.0, seed: int = 11) -> dict[str, int]:
    """Wipe the wealth_* tables and write a fresh market + four portfolios. Returns rows written per portfolio."""
    end = end or date.today()
    wipe(conn)
    history = synthetic_market(end, years, seed)
    prices = history.iloc[WARMUP_DAYS:]

    for ticker in history.columns:
        store_prices(conn, ticker, history[ticker])
    accounts = [
        simulate_ibi(prices),
        simulate_harel(prices),
        simulate_momentum(prices, history),
        simulate_trend(prices, history),
    ]
    for pid, name, kind, description in PORTFOLIOS:
        ensure_portfolio(conn, pid, name, kind, description)
    written = {acct.portfolio_id: insert_txns(conn, acct.txns) for acct in accounts}
    conn.commit()
    return written
