"""ShadowBroker: the paper-trading SDK for external strategy code.

    from app.backend.app.services.wealth.shadow import ShadowBroker

    broker = ShadowBroker("lgbm-v1", name="LightGBM v1", conn=conn)
    broker.deposit(100_000)                                # ILS
    broker.buy("VOO", notional_ils=40_000)
    broker.target_weights({"VOO": 0.6, "TSM": 0.3})         # the rest stays in cash
    broker.sell("TSM")                                      # everything

Every order is filled at the cached close on or before `at` (default: now) and
written to the shared ledger with the same commission, FX spread, slippage and
capital gains tax a real order would carry. Pass `at=` to replay a backtest in
date order; an order can never be dated before the portfolio's last row.
Over HTTP the same orders go to `/api/wealth/shadow/*` (Bearer WEALTH_API_TOKEN).
"""
from __future__ import annotations

import sqlite3
from dataclasses import asdict

import pandas as pd

from .broker import PaperAccount
from .config import FX_TICKER, SHADOW_COSTS, TAXABLE, CostModel
from .ledger import Txn, ensure_portfolio, insert_txns, load_ledger
from .market import load_prices


class ShadowBroker:
    def __init__(self, portfolio_id: str, name: str | None = None, description: str = "",
                 *, conn: sqlite3.Connection, costs: CostModel = SHADOW_COSTS) -> None:
        self.portfolio_id = portfolio_id
        self.costs = costs
        self.conn = conn
        row = self.conn.execute("SELECT portfolio_type FROM wealth_portfolios WHERE id = ?", (portfolio_id,)).fetchone()
        if row is not None and row["portfolio_type"] != "SHADOW":
            raise ValueError(f"{portfolio_id!r} is a {row['portfolio_type']} portfolio, not a shadow one")
        if row is None:
            ensure_portfolio(self.conn, portfolio_id, name or portfolio_id, "SHADOW", description)
            self.conn.commit()

    # -- state ------------------------------------------------------------
    def account(self) -> PaperAccount:
        """The portfolio as the ledger has it right now (cash, positions, tax lots)."""
        ledger = load_ledger(self.conn, self.portfolio_id)
        self._last = ledger["timestamp"].max() if len(ledger) else None
        return PaperAccount.from_ledger(ledger, self.portfolio_id, "SHADOW", self.costs, TAXABLE, None)

    @property
    def cash_ils(self) -> float:
        return self.account().cash_ils

    @property
    def positions(self) -> dict[str, float]:
        return dict(self.account().positions)

    # -- pricing ----------------------------------------------------------
    def _close(self, ticker: str, at: pd.Timestamp) -> float:
        closes = load_prices(self.conn, [ticker], end=at)[ticker].dropna()
        if closes.empty:
            raise LookupError(f"no cached price for {ticker} on or before {at.date()}; refresh market data first")
        return float(closes.iloc[-1])

    def _when(self, at) -> pd.Timestamp:
        when = pd.Timestamp(at) if at is not None else pd.Timestamp.now().floor("s")
        if self._last is not None and when < self._last:
            raise ValueError(f"order dated {when} is before the portfolio's last row ({self._last})")
        return when

    def _save(self, account: PaperAccount) -> list[dict]:
        insert_txns(self.conn, account.txns)
        self.conn.commit()
        return [asdict(t) for t in account.txns]

    # -- orders -----------------------------------------------------------
    def deposit(self, amount_ils: float, at=None) -> list[dict]:
        account = self.account()
        when = self._when(at)
        account.deposit(when, amount_ils, self._close(FX_TICKER, when))
        return self._save(account)

    def withdraw(self, amount_ils: float, at=None) -> list[dict]:
        account = self.account()
        when = self._when(at)
        account.withdraw(when, amount_ils, self._close(FX_TICKER, when))
        return self._save(account)

    def buy(self, ticker: str, quantity: float | None = None, notional_ils: float | None = None, at=None,
            price: float | None = None, currency: str = "USD") -> list[dict]:
        """Buy `quantity` units, or as many whole units as `notional_ils` pays for, costs included."""
        account = self.account()
        when = self._when(at)
        fx = self._close(FX_TICKER, when)
        price = price if price is not None else self._close(ticker, when)
        if quantity is None:
            if notional_ils is None:
                raise ValueError("give quantity or notional_ils")
            quantity = account.affordable_quantity(notional_ils, price, currency, fx)
        if quantity <= 0:
            raise ValueError("nothing to buy: the order rounds to zero units")
        account.buy(when, ticker, quantity, price, currency, fx)
        return self._save(account)

    def sell(self, ticker: str, quantity: float | None = None, at=None, price: float | None = None) -> list[dict]:
        """Sell `quantity` units; with no quantity, the whole position."""
        account = self.account()
        when = self._when(at)
        held = account.positions.get(ticker, 0.0)
        if held <= 0:
            raise ValueError(f"no {ticker} position to sell")
        if quantity is not None and quantity > held + 1e-9:
            raise ValueError(f"cannot sell {quantity} {ticker}: only {held} held")
        fx = self._close(FX_TICKER, when)
        price = price if price is not None else self._close(ticker, when)
        account.sell(when, ticker, held if quantity is None else quantity, price, account.currencies[ticker], fx)
        return self._save(account)

    def target_weights(self, weights: dict[str, float], at=None, currency: str = "USD",
                       min_trade_pct: float = 0.02) -> list[dict]:
        """Rebalance to fractions of equity (must sum to <= 1; the remainder is cash)."""
        if any(w < 0 for w in weights.values()) or sum(weights.values()) > 1 + 1e-9:
            raise ValueError("weights must be non-negative and sum to at most 1")
        account = self.account()
        when = self._when(at)
        fx = self._close(FX_TICKER, when)
        tickers = {*weights, *account.positions}
        prices = {t: self._close(t, when) for t in tickers}
        account.rebalance(when, weights, prices, fx, {t: currency for t in weights}, min_trade_pct)
        return self._save(account)

    def submit(self, txns: list[Txn]) -> int:
        """Escape hatch: append ready-made ledger rows (they must belong to this portfolio)."""
        if any(t.portfolio_id != self.portfolio_id or t.portfolio_type != "SHADOW" for t in txns):
            raise ValueError("rows must belong to this shadow portfolio")
        count = insert_txns(self.conn, txns)
        self.conn.commit()
        return count
