"""Return mathematics: TWR, XIRR, CAGR, Sharpe, drawdown, alpha."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import TRADING_DAYS


def twr_returns(value: pd.Series, flows: pd.Series | None = None, addback: pd.Series | None = None) -> pd.Series:
    """Daily time-weighted sub-period returns.

    Each day is its own sub-period, so deposits and withdrawals drop out:

        r_t = (V_t + A_t - F_t) / V_{t-1} - 1

    V = end-of-day value, F = external flow of the day (deposit +, withdrawal -),
    counted at the close: new money earns nothing on the day it arrives, money
    taken out earns the full day. When the portfolio is (all but) empty before
    an inflow - the first deposit - the flow itself is the capital at work:

        r_t = (V_t + A_t) / (V_{t-1} + F_t) - 1

    A = costs paid during the day that this view wants to ignore (fees for a
    gross view); pass None for none. A day with no capital at work returns 0.
    """
    v = value.to_numpy(dtype=float)
    f = np.zeros(len(v)) if flows is None else flows.reindex(value.index).fillna(0.0).to_numpy(dtype=float)
    a = np.zeros(len(v)) if addback is None else addback.reindex(value.index).fillna(0.0).to_numpy(dtype=float)
    prev = np.concatenate(([0.0], v[:-1]))
    funding = (f > 0) & (prev < 0.01 * f)  # an inflow into an empty portfolio
    base = np.where(funding, prev + f, prev)
    gain = np.where(funding, v + a, v + a - f)
    out = np.zeros(len(v))
    ok = base > 1e-9
    out[ok] = gain[ok] / base[ok] - 1.0
    return pd.Series(out, index=value.index, name="twr")


def growth(returns: pd.Series) -> pd.Series:
    """Cumulative growth factor, 1.0 = start."""
    return (1.0 + returns).cumprod()


def total_return(returns: pd.Series) -> float:
    return float(growth(returns).iloc[-1] - 1.0) if len(returns) else 0.0


def rebase(returns: pd.Series, start=None, end=None) -> pd.Series:
    """Cumulative return re-anchored to 0.0 at the first day of the window."""
    g = growth(returns)
    window = g.loc[start:end]
    if window.empty:
        return window
    return window / window.iloc[0] - 1.0


def cagr(returns: pd.Series) -> float:
    if len(returns) < 2:
        return float("nan")
    days = (returns.index[-1] - returns.index[0]).days
    if days <= 0:
        return float("nan")
    total = growth(returns).iloc[-1]
    return float(total ** (365.25 / days) - 1.0) if total > 0 else -1.0


def volatility(returns: pd.Series) -> float:
    return float(returns.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(returns) > 2 else float("nan")


def sharpe(returns: pd.Series, risk_free_annual: float = 0.0) -> float:
    if len(returns) < 3:
        return float("nan")
    excess = returns - risk_free_annual / TRADING_DAYS
    sd = excess.std(ddof=1)
    return float(excess.mean() / sd * np.sqrt(TRADING_DAYS)) if sd > 0 else float("nan")


def max_drawdown(returns: pd.Series) -> float:
    """Worst peak-to-trough decline, as a negative fraction."""
    if returns.empty:
        return 0.0
    g = growth(returns)
    peak = np.maximum(g.cummax(), 1.0)
    return float((g / peak - 1.0).min())


def jensen_alpha(returns: pd.Series, benchmark: pd.Series) -> tuple[float, float]:
    """(annualized alpha, beta) of a regression of daily returns on the benchmark's."""
    joined = pd.concat([returns, benchmark], axis=1, join="inner").dropna()
    if len(joined) < 3 or joined.iloc[:, 1].var() == 0:
        return float("nan"), float("nan")
    beta = float(joined.iloc[:, 0].cov(joined.iloc[:, 1]) / joined.iloc[:, 1].var())
    alpha_daily = joined.iloc[:, 0].mean() - beta * joined.iloc[:, 1].mean()
    return float(alpha_daily * TRADING_DAYS), beta


def xnpv(rate: float, dates, amounts) -> float:
    t0 = pd.Timestamp(dates[0])
    years = np.array([(pd.Timestamp(d) - t0).days / 365.0 for d in dates])
    return float(np.sum(np.asarray(amounts, dtype=float) / (1.0 + rate) ** years))


def _bisect(func, lo: float, hi: float, f_lo: float, xtol: float = 1e-10, maxiter: int = 500) -> float:
    """Root of `func` on [lo, hi], where func(lo) and func(hi) differ in sign."""
    for _ in range(maxiter):
        mid = (lo + hi) / 2.0
        f_mid = func(mid)
        if f_mid == 0.0 or (hi - lo) / 2.0 < xtol:
            return mid
        if (f_mid > 0) == (f_lo > 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def xirr(dates, amounts) -> float:
    """Money-weighted annual return of dated cash flows (investor's view: money in is negative).

    NaN when the flows never change sign, i.e. no rate can solve them.
    """
    amounts = np.asarray(amounts, dtype=float)
    if len(amounts) < 2 or not ((amounts > 0).any() and (amounts < 0).any()):
        return float("nan")
    lo, hi = -0.9999, 10.0
    f_lo, f_hi = xnpv(lo, dates, amounts), xnpv(hi, dates, amounts)
    while f_lo * f_hi > 0 and hi < 1e6:
        hi *= 10
        f_hi = xnpv(hi, dates, amounts)
    if f_lo * f_hi > 0:
        return float("nan")
    if f_lo == 0.0:
        return lo
    if f_hi == 0.0:
        return hi
    return float(_bisect(lambda rate: xnpv(rate, dates, amounts), lo, hi, f_lo))


def xirr_from_series(value: pd.Series, flows: pd.Series) -> float:
    """XIRR of a portfolio: its external flows, closed out at the final value."""
    moved = flows[flows != 0]
    dates = list(moved.index) + [value.index[-1]]
    amounts = list(-moved.to_numpy()) + [float(value.iloc[-1])]
    return xirr(dates, amounts)
