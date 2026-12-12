"""Market data: a local cache of daily closes (assets, benchmark, USDILS=X).

Everything downstream reads from the cache; `refresh()` is the only code that
talks to the network, and it imports yfinance lazily so the engine and the
tests run offline.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import date, timedelta

import pandas as pd

from .config import BENCHMARK_TICKER, FX_TICKER


def store_prices(conn: sqlite3.Connection, ticker: str, closes: pd.Series) -> int:
    closes = closes.dropna()
    rows = [(ticker, pd.Timestamp(d).strftime("%Y-%m-%d"), float(v)) for d, v in closes.items()]
    conn.executemany(
        "INSERT INTO wealth_prices (ticker, date, close) VALUES (?,?,?) "
        "ON CONFLICT(ticker, date) DO UPDATE SET close = excluded.close",
        rows,
    )
    return len(rows)


def load_prices(conn: sqlite3.Connection, tickers: Iterable[str], start=None, end=None) -> pd.DataFrame:
    """Wide frame of cached closes: index = date, one column per ticker (native currency)."""
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return pd.DataFrame()
    sql = f"SELECT ticker, date, close FROM wealth_prices WHERE ticker IN ({','.join('?' * len(tickers))})"
    params: list = list(tickers)
    if start is not None:
        sql += " AND date >= ?"
        params.append(pd.Timestamp(start).strftime("%Y-%m-%d"))
    if end is not None:
        sql += " AND date <= ?"
        params.append(pd.Timestamp(end).strftime("%Y-%m-%d"))
    raw = pd.read_sql_query(sql, conn, params=params)
    if raw.empty:
        return pd.DataFrame(columns=tickers)
    raw["date"] = pd.to_datetime(raw["date"])
    wide = raw.pivot(index="date", columns="ticker", values="close").sort_index()
    return wide.reindex(columns=tickers)


def load_fx(conn: sqlite3.Connection, start=None, end=None) -> pd.Series:
    """ILS per one USD, by date."""
    frame = load_prices(conn, [FX_TICKER], start, end)
    return frame[FX_TICKER].dropna().rename("fx")


def cached_range(conn: sqlite3.Connection, ticker: str) -> tuple[date, date] | None:
    row = conn.execute("SELECT MIN(date), MAX(date) FROM wealth_prices WHERE ticker = ?", (ticker,)).fetchone()
    if row[0] is None:
        return None
    return date.fromisoformat(row[0]), date.fromisoformat(row[1])


MAX_QUIET_DAYS = 5  # markets never close for longer: a wider hole in the cache is missing data


def missing_spans(conn: sqlite3.Connection, ticker: str, start: date, end: date) -> list[tuple[date, date]]:
    """The parts of [start, end] the cache does not cover: before, after, and holes in between.

    A statement import writes one price per statement day, so the cache can hold a few
    lonely days with months of nothing between them; those months are missing too.
    """
    rows = conn.execute(
        "SELECT date FROM wealth_prices WHERE ticker = ? AND date BETWEEN ? AND ? ORDER BY date",
        (ticker, start.isoformat(), end.isoformat()),
    ).fetchall()
    days = [date.fromisoformat(r[0]) for r in rows]
    if not days:
        return [(start, end)]
    one = timedelta(days=1)
    spans = [(start, days[0] - one)] if start < days[0] else []
    spans += [(a + one, b - one) for a, b in zip(days, days[1:], strict=False) if (b - a).days > MAX_QUIET_DAYS]
    if end > days[-1]:
        spans.append((days[-1] + one, end))
    return spans


def refresh(conn: sqlite3.Connection, tickers: Iterable[str], start: date, end: date | None = None) -> dict[str, int]:
    """Download whatever the cache is missing for `tickers` (+ USDILS=X) from Yahoo Finance.

    Only what `missing_spans` reports is fetched.
    Returns the number of rows written per ticker.
    """
    import yfinance as yf  # lazy: network-only dependency

    end = end or date.today()
    written: dict[str, int] = {}
    failures: list[Exception] = []
    attempted = 0
    for ticker in dict.fromkeys([*tickers, FX_TICKER]):
        spans = missing_spans(conn, ticker, start, end)
        count = 0
        if spans:
            attempted += 1
        try:
            for span_start, span_end in spans:
                data = yf.download(
                    ticker, start=span_start.isoformat(), end=(span_end + timedelta(days=1)).isoformat(),
                    auto_adjust=False, progress=False,
                )
                if data is None or data.empty:
                    continue
                closes = data["Close"]
                if isinstance(closes, pd.DataFrame):  # yfinance returns a column level per ticker
                    closes = closes.iloc[:, 0]
                count += store_prices(conn, ticker, closes)
        except Exception as exc:  # one unknown / failing ticker must not cost the others their prices
            failures.append(exc)
        written[ticker] = count
    if attempted and len(failures) == attempted:
        raise failures[0]  # nothing could be fetched at all: the network or Yahoo is down
    conn.commit()
    return written


def refresh_all(conn: sqlite3.Connection, extra: Iterable[str] = (), start: date | None = None) -> dict[str, int]:
    """Refresh every traded non-provident ticker, the benchmark and USD/ILS from the first ledger day.

    Shared by `POST /api/wealth/market/refresh` and the nightly cron job.
    """
    rows = conn.execute(
        "SELECT DISTINCT asset_ticker FROM wealth_transactions "
        "WHERE action IN ('BUY','SELL') AND portfolio_type != 'PROVIDENT'"
    ).fetchall()
    tickers = sorted({r[0] for r in rows} | set(extra) | {BENCHMARK_TICKER})
    first = conn.execute("SELECT MIN(timestamp) FROM wealth_transactions").fetchone()[0]
    start = start or (date.fromisoformat(first[:10]) if first else date.today())
    return refresh(conn, tickers, start)
