"""Israeli capital gains tax: FIFO lots, real (index-adjusted) gains, liability layer.

See `TaxModel` in config.py for the modelling assumptions.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .config import TAXABLE, TaxModel
from .ledger import lot_cost

_EPS = 1e-9


def real_gain(proceeds_ils, cost_ils, index_ratio):
    """Taxable real gain of one lot. Works on scalars and numpy arrays.

    index_ratio = index now / index at purchase (USD/ILS rate for a USD asset,
    CPI for an ILS asset).
    """
    nominal = np.asarray(proceeds_ils, dtype=float) - cost_ils
    inflationary = cost_ils * np.maximum(np.asarray(index_ratio, dtype=float) - 1.0, 0.0)
    return np.where(nominal > 0, np.maximum(nominal - inflationary, 0.0), nominal)


@dataclass
class Lot:
    ticker: str
    currency: str
    quantity: float
    cost_ils: float  # cost of the remaining quantity, purchase costs included
    index_open: float  # USD/ILS rate (USD asset) or CPI (ILS asset) at purchase


def cpi_at(cpi: pd.Series | None, day) -> float:
    if cpi is None or cpi.empty:
        return 1.0
    pos = cpi.index.searchsorted(pd.Timestamp(day), side="right") - 1
    return float(cpi.iloc[max(pos, 0)])


class TaxLots:
    """FIFO lot book of one portfolio. Realized losses are kept as a shield against later gains."""

    def __init__(self, tax: TaxModel = TAXABLE, cpi: pd.Series | None = None) -> None:
        self.tax = tax
        self.cpi = cpi
        self.lots: dict[str, list[Lot]] = {}
        self.loss_shield = 0.0
        self.realized_real_gain = 0.0

    def _index(self, currency: str, day, fx: float) -> float:
        return fx if currency == "USD" else cpi_at(self.cpi, day)

    def quantity(self, ticker: str) -> float:
        return sum(lot.quantity for lot in self.lots.get(ticker, []))

    def buy(self, ticker: str, currency: str, quantity: float, cost_ils: float, day, fx: float) -> None:
        if quantity <= 0:
            return
        self.lots.setdefault(ticker, []).append(
            Lot(ticker, currency, quantity, cost_ils, self._index(currency, day, fx))
        )

    def sell(self, ticker: str, quantity: float, proceeds_ils: float, day, fx: float) -> float:
        """Consume lots FIFO; return the tax due on this sale (0 for a deferred portfolio)."""
        held = self.quantity(ticker)
        if quantity > held + 1e-6:
            raise ValueError(f"cannot sell {quantity} {ticker}: only {held} held")
        if quantity <= 0:
            return 0.0
        price_ils = proceeds_ils / quantity
        remaining, gain = quantity, 0.0
        lots = self.lots[ticker]
        while remaining > _EPS and lots:
            lot = lots[0]
            take = min(lot.quantity, remaining)
            cost = lot.cost_ils * take / lot.quantity
            ratio = self._index(lot.currency, day, fx) / lot.index_open
            gain += float(real_gain(take * price_ils, cost, ratio))
            lot.quantity -= take
            lot.cost_ils -= cost
            remaining -= take
            if lot.quantity <= _EPS:
                lots.pop(0)
        self.realized_real_gain += gain
        if gain <= 0:
            self.loss_shield += -gain
            return 0.0
        taxable = max(gain - self.loss_shield, 0.0)
        self.loss_shield -= gain - taxable
        return 0.0 if self.tax.deferred else taxable * self.tax.rate

    def snapshot(self) -> list[Lot]:
        return [replace(lot) for lots in self.lots.values() for lot in lots]


def unrealized_liability(ledger: pd.DataFrame, prices: pd.DataFrame, fx: pd.Series, index: pd.DatetimeIndex,
                         tax: TaxModel = TAXABLE, cpi: pd.Series | None = None) -> pd.Series:
    """Tax that would be due if every open lot were sold at each day's close.

    `ledger` must carry a `vday` column (the valuation day of each row);
    `prices` (native closes) and `fx` must already be aligned to `index`.
    Gains and losses offset inside the portfolio, carried realized losses included.
    """
    liability = pd.Series(0.0, index=index)
    if tax.deferred or ledger.empty:
        return liability
    trades = ledger[ledger["action"].isin(["BUY", "SELL"])]
    if trades.empty:
        return liability

    book = TaxLots(tax, cpi)
    fx_values = fx.to_numpy(dtype=float)
    if cpi is None or cpi.empty:
        cpi_daily = np.ones(len(index))
    else:
        cpi_daily = cpi.reindex(cpi.index.union(index)).ffill().bfill().reindex(index).to_numpy(dtype=float)
    price_values = {ticker: prices[ticker].to_numpy(dtype=float) for ticker in trades["asset_ticker"].unique()}

    grouped = {day: rows for day, rows in trades.groupby("vday", sort=True)}
    days = sorted(grouped)
    starts = index.get_indexer(pd.DatetimeIndex(days))
    out = liability.to_numpy(copy=True)
    for i, day in enumerate(days):
        for row in grouped[day].itertuples():
            if row.action == "BUY":
                book.buy(row.asset_ticker, row.currency, row.quantity, lot_cost(row), row.timestamp,
                         row.fx_rate_usd_ils)
            else:
                book.sell(row.asset_ticker, row.quantity, row.notional_ils - row.commission_ils,
                          row.timestamp, row.fx_rate_usd_ils)
        lo = starts[i]
        hi = starts[i + 1] if i + 1 < len(days) else len(index)
        total = np.zeros(hi - lo)
        for lot in book.snapshot():
            px = price_values[lot.ticker][lo:hi]
            if lot.currency == "USD":
                proceeds = lot.quantity * px * fx_values[lo:hi]
                ratio = fx_values[lo:hi] / lot.index_open
            else:
                proceeds = lot.quantity * px
                ratio = cpi_daily[lo:hi] / lot.index_open
            total += real_gain(proceeds, lot.cost_ils, ratio)
        out[lo:hi] = np.maximum(total - book.loss_shield, 0.0) * tax.rate
    return pd.Series(out, index=index)
