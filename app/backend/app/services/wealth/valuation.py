"""Daily valuation of a portfolio from its ledger, in ILS and USD, under each truth mode."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import BENCHMARK_TICKER, TAXABLE, TRUTH_MODES, TaxModel
from .performance import twr_returns
from .tax import unrealized_liability


def align(frame, index: pd.DatetimeIndex):
    """Reindex closes onto the valuation calendar, carrying the last close over gaps."""
    return frame.reindex(frame.index.union(index)).ffill().reindex(index)


def snap_days(days: pd.Series, index: pd.DatetimeIndex) -> pd.Series:
    """Move each event day to the first valuation day on or after it (last day if beyond)."""
    pos = np.minimum(index.searchsorted(days.to_numpy()), len(index) - 1)
    return pd.Series(index[pos], index=days.index)


@dataclass
class Valuation:
    """Daily state of one portfolio (or a sum of portfolios), all money in ILS.

    daily columns: value_ils, cash_ils, holdings_ils, flow_ils, fees_ils,
    tax_paid_ils (the last three are per-day amounts), tax_liability_ils,
    liability_in_ils (per day: the tax liability that arrived with positions
    opened from a statement, on their old cost), fx.
    """

    daily: pd.DataFrame
    positions: pd.DataFrame  # units held per ticker
    holdings: pd.DataFrame  # ILS value per ticker

    def series(self, mode: str = "NET_FEES", currency: str = "ILS") -> pd.DataFrame:
        """value / flow / addback for one truth mode and currency.

        GROSS     - as if no fee and no tax had ever been paid
        NET_FEES  - after every fee; taxes actually paid are ignored
        NET_TAX   - after fees, taxes paid and the unrealized tax liability; the liability
                    positions arrive with nets the flow that brought them, so it is
                    not a loss of the day they were opened
        `display` is the value to plot: `value` plus the cumulative add-back.
        """
        if mode not in TRUTH_MODES:
            raise ValueError(f"unknown truth mode {mode!r}")
        d = self.daily
        value, flow = d["value_ils"], d["flow_ils"]
        if mode == "GROSS":
            addback = d["fees_ils"] + d["tax_paid_ils"]
        elif mode == "NET_FEES":
            addback = d["tax_paid_ils"]
        else:
            value = value - d["tax_liability_ils"]
            if "liability_in_ils" in d.columns:
                flow = flow - d["liability_in_ils"]
            addback = pd.Series(0.0, index=d.index)
        out = pd.DataFrame({"value": value, "flow": flow, "addback": addback})
        out["display"] = out["value"] + out["addback"].cumsum()
        if currency == "USD":
            out = out.div(d["fx"], axis=0)
            out["display"] = out["value"] + out["addback"].cumsum()
        elif currency != "ILS":
            raise ValueError(f"unknown currency {currency!r}")
        return out

    def returns(self, mode: str = "NET_FEES", currency: str = "ILS") -> pd.Series:
        s = self.series(mode, currency)
        return twr_returns(s["value"], s["flow"], s["addback"])


def build_valuation(ledger: pd.DataFrame, prices: pd.DataFrame, fx: pd.Series, *, tax: TaxModel = TAXABLE,
                    cpi: pd.Series | None = None, end=None) -> Valuation:
    """Replay a ledger (see ledger.enrich) against daily closes.

    prices: native closes, one column per ticker. fx: ILS per USD.
    The calendar runs over business days from the first event to `end`
    (default: the last cached FX day).
    """
    if ledger.empty:
        raise ValueError("empty ledger")
    last = pd.Timestamp(end) if end is not None else max(fx.index.max(), ledger["day"].max())
    index = pd.bdate_range(ledger["day"].min(), last)
    if len(index) == 0:
        index = pd.DatetimeIndex([ledger["day"].min()])
    ledger = ledger.copy()
    ledger["vday"] = snap_days(ledger["day"], index)
    fx_daily = align(fx, index).bfill()
    if fx_daily.isna().any():
        raise ValueError("no USD/ILS rate available for the valuation window")

    def daily_sum(column: str) -> pd.Series:
        return ledger.groupby("vday")[column].sum().reindex(index, fill_value=0.0)

    trades = ledger[ledger["position_delta"] != 0]
    if trades.empty:
        positions = pd.DataFrame(index=index)
    else:
        positions = (
            trades.pivot_table(index="vday", columns="asset_ticker", values="position_delta", aggfunc="sum")
            .reindex(index, fill_value=0.0).fillna(0.0).cumsum()
        )
    positions = positions.where(positions.abs() > 1e-9, 0.0)
    tickers = list(positions.columns)
    missing = [t for t in tickers if t not in prices.columns]
    if missing:
        raise ValueError(f"no cached prices for {missing}")
    px = align(prices[tickers], index) if tickers else pd.DataFrame(index=index)
    currency = trades.groupby("asset_ticker")["currency"].last()
    conv = pd.DataFrame({t: fx_daily if currency[t] == "USD" else 1.0 for t in tickers}, index=index)
    held = positions != 0
    if tickers and px.where(held).isna().where(held, False).any().any():
        bad = [t for t in tickers if px[t][held[t]].isna().any()]
        raise ValueError(f"missing prices while holding {bad}")
    holdings = (positions * px.fillna(0.0) * conv) if tickers else pd.DataFrame(index=index)

    cash = daily_sum("cash_delta_ils").cumsum()
    liability = unrealized_liability(ledger, px, fx_daily, index, tax, cpi)
    # Positions opened from a statement carry their old cost, so they come with tax already owed
    arrivals = ledger.loc[(ledger["action"] == "BUY") & ledger["basis_ils"].notna(), "vday"].unique()
    liability_in = liability.diff().fillna(liability).where(index.isin(arrivals), 0.0)
    daily = pd.DataFrame({
        "value_ils": cash + holdings.sum(axis=1),
        "cash_ils": cash,
        "holdings_ils": holdings.sum(axis=1),
        "flow_ils": daily_sum("flow_ils"),
        "fees_ils": daily_sum("fee_ils"),
        "tax_paid_ils": daily_sum("tax_ils"),
        "tax_liability_ils": liability,
        "liability_in_ils": liability_in,
        "fx": fx_daily,
    })
    return Valuation(daily, positions, holdings)


def combine(valuations: list[Valuation]) -> Valuation:
    """Sum several portfolios into one (e.g. total net worth). Days before a portfolio starts count as 0."""
    index = valuations[0].daily.index
    for v in valuations[1:]:
        index = index.union(v.daily.index)
    money = [c for c in valuations[0].daily.columns if c != "fx"]
    daily = sum(v.daily[money].reindex(index, fill_value=0.0) for v in valuations)
    fx = pd.concat([v.daily["fx"] for v in valuations]).groupby(level=0).first().reindex(index).ffill().bfill()
    daily["fx"] = fx
    positions = pd.concat([v.positions.reindex(index, fill_value=0.0) for v in valuations], axis=1)
    holdings = pd.concat([v.holdings.reindex(index, fill_value=0.0) for v in valuations], axis=1)
    return Valuation(daily, positions.T.groupby(level=0).sum().T, holdings.T.groupby(level=0).sum().T)


def benchmark_returns(prices: pd.DataFrame, fx: pd.Series, index: pd.DatetimeIndex, currency: str = "ILS",
                      ticker: str = BENCHMARK_TICKER) -> pd.Series:
    """Daily returns of the USD benchmark over `index`; in ILS mode the USD/ILS move is included."""
    level = align(prices[ticker], index).bfill()
    if currency == "ILS":
        level = level * align(fx, index).bfill()
    return level.pct_change().fillna(0.0).rename("benchmark")
