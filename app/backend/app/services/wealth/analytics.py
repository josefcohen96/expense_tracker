"""Read side: valuations, windowed metrics, chart series and holdings straight from the database.

No CPI is stored in this app, so every engine call gets `cpi=None`.
"""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from . import performance as perf
from .broker import PaperAccount
from .config import BENCHMARK_TICKER, TAX_DEFERRED, TAXABLE, TaxModel
from .ledger import load_ledger
from .market import load_fx, load_prices
from .tax import cpi_at, real_gain
from .valuation import Valuation, benchmark_returns, build_valuation, combine

NET_WORTH_ID = "net-worth"
NET_WORTH_NAME = "הכול יחד"
NO_FX_MESSAGE = "אין שער דולר שמור. נסו רענון שערים."
BENCHMARK_ID = "benchmark"


def tax_model_for(portfolio_type: str) -> TaxModel:
    return TAX_DEFERRED if portfolio_type == "PROVIDENT" else TAXABLE


def list_portfolios(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, name, portfolio_type, description FROM wealth_portfolios ORDER BY rowid").fetchall()


def holds_usd_asset(ledger: pd.DataFrame) -> bool:
    trades = ledger[ledger["position_delta"] != 0]
    return bool((trades["currency"] == "USD").any())


def require_fx_for(currency: str, fx: pd.Series) -> None:
    """A dollar view needs at least one cached USD/ILS close."""
    if currency == "USD" and fx.empty:
        raise ValueError(NO_FX_MESSAGE)


def valuation_fx(ledger: pd.DataFrame, fx: pd.Series) -> pd.Series:
    """The cached USD/ILS closes; with none at all, a flat 1.0 line for a portfolio holding no USD asset.

    That stand-in only fills the calendar of an all-shekel portfolio (a provident fund entered before
    any price refresh); its dollar view stays refused (`require_fx_for`).
    """
    if not fx.empty or holds_usd_asset(ledger):
        return fx
    last = max(ledger["day"].max(), pd.Timestamp.today().normalize())
    days = pd.bdate_range(ledger["day"].min(), last)
    if len(days) == 0:
        days = pd.DatetimeIndex([ledger["day"].min()])
    return pd.Series(1.0, index=days, name="fx")


def portfolio_valuation(conn: sqlite3.Connection, portfolio_id: str, end=None) -> Valuation:
    ledger = load_ledger(conn, portfolio_id)
    if ledger.empty:
        raise ValueError(f"portfolio {portfolio_id!r} has no transactions")
    tickers = ledger.loc[ledger["position_delta"] != 0, "asset_ticker"].unique()
    fx = load_fx(conn)
    if fx.empty and holds_usd_asset(ledger):
        raise ValueError("no USD/ILS rate cached")
    return build_valuation(
        ledger, load_prices(conn, tickers), valuation_fx(ledger, fx),
        tax=tax_model_for(ledger["portfolio_type"].iloc[0]), cpi=None, end=end,
    )


def all_valuations(conn: sqlite3.Connection) -> tuple[list[dict], list[str]]:
    """Every portfolio that can be valued, total net worth first; plus a warning per one that cannot."""
    entries, warnings = [], []
    for p in list_portfolios(conn):
        try:
            valuation = portfolio_valuation(conn, p["id"])
        except (ValueError, KeyError) as exc:
            warnings.append(f"{p['id']}: {exc}")
            continue
        entries.append({"id": p["id"], "name": p["name"], "type": p["portfolio_type"], "valuation": valuation})
    owned = [e["valuation"] for e in entries if e["type"] != "SHADOW"]
    if owned:
        entries.insert(0, {"id": NET_WORTH_ID, "name": NET_WORTH_NAME, "type": "TOTAL",
                           "valuation": combine(owned)})
    return entries, warnings


def net_worth(conn: sqlite3.Connection, end=None) -> Valuation:
    """Real + provident portfolios together. Shadow portfolios are paper money and stay out."""
    ids = [p["id"] for p in list_portfolios(conn) if p["portfolio_type"] != "SHADOW"]
    return combine([portfolio_valuation(conn, pid, end) for pid in ids])


def _window(valuation: Valuation, mode: str, currency: str, start=None, end=None):
    """Series and returns cut to [start, end]; a window opening mid-life starts from a 0% day."""
    series = valuation.series(mode, currency).loc[start:end]
    returns = valuation.returns(mode, currency).loc[start:end].copy()
    rebased = len(returns) > 0 and returns.index[0] > valuation.daily.index[0]
    if rebased:
        returns.iloc[0] = 0.0
    return series, returns, rebased


def metrics(valuation: Valuation, benchmark: pd.Series, mode: str, currency: str, start=None, end=None) -> dict:
    series, returns, rebased = _window(valuation, mode, currency, start, end)
    if returns.empty:
        return {}
    bench = benchmark.reindex(returns.index).fillna(0.0)
    bench.iloc[0] = 0.0
    alpha, beta = perf.jensen_alpha(returns, bench)
    d = valuation.daily.loc[returns.index[0]:returns.index[-1]]
    flows = series["flow"].copy()
    if rebased:  # the opening value is the money put to work at the start of the window
        flows.iloc[0] = series["value"].iloc[0]
    arrived = d["liability_in_ils"].iloc[1:] if rebased else d["liability_in_ils"]  # owed before it got here
    liability_change = (d["tax_liability_ils"].iloc[-1] - (d["tax_liability_ils"].iloc[0] if rebased else 0.0)
                        - arrived.sum())
    return {
        "net_return": perf.total_return(returns),
        "cagr": perf.cagr(returns),
        "xirr": perf.xirr_from_series(series["value"], flows),
        "alpha_vs_benchmark": perf.cagr(returns) - perf.cagr(bench),
        "jensen_alpha": alpha,
        "beta": beta,
        "sharpe": perf.sharpe(returns),
        "volatility": perf.volatility(returns),
        "max_drawdown": perf.max_drawdown(returns),
        "value": float(series["value"].iloc[-1]),
        "total_fees_ils": float(d["fees_ils"].sum()),
        "tax_paid_ils": float(d["tax_paid_ils"].sum()),
        "tax_drag_ils": float(d["tax_paid_ils"].sum() + liability_change),
    }


def _has_benchmark(prices: pd.DataFrame) -> bool:
    return BENCHMARK_TICKER in prices.columns and bool(prices[BENCHMARK_TICKER].notna().any())


def leaderboard(conn: sqlite3.Connection, mode: str = "NET_FEES", currency: str = "ILS",
                start=None, end=None) -> pd.DataFrame:
    """One row per portfolio, plus total net worth and the S&P 500 over the same window."""
    prices, fx = load_prices(conn, [BENCHMARK_TICKER]), load_fx(conn)
    require_fx_for(currency, fx)
    entries, _ = all_valuations(conn)
    rows = []
    for e in entries:
        bench = benchmark_returns(prices, fx, e["valuation"].daily.index, currency)
        found = metrics(e["valuation"], bench, mode, currency, start, end)
        if found:
            rows.append({"id": e["id"], "name": e["name"], "type": e["type"], **found})
    if entries and _has_benchmark(prices) and not fx.empty:
        index = entries[0]["valuation"].daily.index
        for e in entries[1:]:
            index = index.union(e["valuation"].daily.index)
        bench = benchmark_returns(prices, fx, index, currency).loc[start:end]
        if len(bench):
            bench.iloc[0] = 0.0
            rows.append({
                "id": BENCHMARK_ID, "name": "S&P 500", "type": "BENCHMARK",
                "net_return": perf.total_return(bench), "cagr": perf.cagr(bench), "alpha_vs_benchmark": 0.0,
                "sharpe": perf.sharpe(bench), "volatility": perf.volatility(bench),
                "max_drawdown": perf.max_drawdown(bench), "beta": 1.0,
            })
    return pd.DataFrame(rows).set_index("id") if rows else pd.DataFrame()


def timeseries(conn: sqlite3.Connection, mode: str = "NET_FEES", currency: str = "ILS",
               start=None, end=None) -> dict:
    """Chart lines: per portfolio the cumulative return rebased to 0 at the window start, and its value."""
    prices, fx = load_prices(conn, [BENCHMARK_TICKER]), load_fx(conn)
    require_fx_for(currency, fx)
    entries, warnings = all_valuations(conn)
    lines, index = [], None
    for e in entries:
        series, returns, _ = _window(e["valuation"], mode, currency, start, end)
        if returns.empty:
            continue
        index = returns.index if index is None else index.union(returns.index)
        lines.append({
            "id": e["id"], "name": e["name"], "type": e["type"],
            "dates": [d.strftime("%Y-%m-%d") for d in returns.index],
            "pct": (perf.growth(returns) - 1.0).round(6).tolist(),
            "value": series["display"].round(2).tolist(),
            "daily_return": returns.round(8).tolist(),
        })
    if index is not None and _has_benchmark(prices) and not fx.empty:
        bench = benchmark_returns(prices, fx, index, currency)
        bench.iloc[0] = 0.0
        level = prices[BENCHMARK_TICKER].reindex(prices.index.union(index)).ffill().reindex(index).bfill()
        if currency == "ILS":
            level = level * fx.reindex(fx.index.union(index)).ffill().reindex(index).bfill()
        lines.append({
            "id": BENCHMARK_ID, "name": "S&P 500", "type": "BENCHMARK",
            "dates": [d.strftime("%Y-%m-%d") for d in index],
            "pct": (perf.growth(bench) - 1.0).round(6).tolist(),
            "value": level.round(2).tolist(),
            "daily_return": bench.round(8).tolist(),
        })
    return {"mode": mode, "currency": currency, "series": lines, "warnings": warnings, "has_fx": not fx.empty}


def holdings(conn: sqlite3.Connection, portfolio_id: str) -> dict:
    """Open positions with cost basis, gross P&L and the tax each would owe if sold today (all ILS)."""
    ledger = load_ledger(conn, portfolio_id)
    if ledger.empty:
        raise ValueError(f"portfolio {portfolio_id!r} has no transactions")
    kind = ledger["portfolio_type"].iloc[0]
    tax, cpi = tax_model_for(kind), None  # no CPI kept: ILS assets taxed on the nominal gain
    acct = PaperAccount.from_ledger(ledger, portfolio_id, kind, tax=tax, cpi=cpi)
    fx_series = load_fx(conn)
    if fx_series.empty and any(acct.currencies[t] == "USD" for t in acct.positions):
        raise ValueError(NO_FX_MESSAGE)
    fx = float(fx_series.iloc[-1]) if len(fx_series) else None  # None: no USD/ILS cached, all-shekel portfolio
    prices = load_prices(conn, list(acct.positions)).ffill()
    today = fx_series.index[-1] if len(fx_series) else ledger["day"].max()
    rows, total = [], acct.cash_ils
    for ticker, quantity in acct.positions.items():
        currency = acct.currencies[ticker]
        price = float(prices[ticker].dropna().iloc[-1])
        value = quantity * price * (fx if currency == "USD" else 1.0)
        lots = acct.lots.lots.get(ticker, [])
        cost = sum(lot.cost_ils for lot in lots)
        index_now = fx if currency == "USD" else cpi_at(cpi, today)
        gain = sum(
            float(real_gain(value * lot.quantity / quantity, lot.cost_ils, index_now / lot.index_open)) for lot in lots
        )
        est_tax = 0.0 if tax.deferred else max(gain, 0.0) * tax.rate
        total += value
        rows.append({
            "ticker": ticker, "currency": currency, "quantity": quantity, "price": price,
            "value_ils": value, "cost_ils": cost, "pnl_gross_ils": value - cost,
            "est_tax_ils": est_tax, "pnl_net_ils": value - cost - est_tax,
            "pnl_gross_pct": (value / cost - 1.0) if cost > 0 else None,
        })
    rows.sort(key=lambda r: -r["value_ils"])
    for row in rows:
        row["weight"] = row["value_ils"] / total if total > 0 else 0.0
    return {
        "portfolio_id": portfolio_id, "type": kind, "fx": fx, "as_of": today.strftime("%Y-%m-%d"),
        "cash_ils": acct.cash_ils, "total_ils": total, "holdings": rows,
        "fees_by_kind_ils": fee_breakdown(ledger),
    }


def fee_breakdown(ledger: pd.DataFrame) -> dict[str, float]:
    """Where the costs went: broker commissions, then each FEE label."""
    out = {"COMMISSION": float(ledger["commission_ils"].sum())}
    fees = ledger[ledger["action"] == "FEE"].groupby("asset_ticker")["notional_ils"].sum()
    out.update({label: float(amount) for label, amount in fees.items()})
    out["TAX_WITHHELD"] = float(ledger["tax_ils"].sum())
    return {k: v for k, v in out.items() if v > 0}


def to_jsonable(value):
    """Replace NaN / inf with None, recursively, so the payload is valid JSON."""
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return None if not np.isfinite(value) else float(value)
    if isinstance(value, np.integer):
        return int(value)
    return value
