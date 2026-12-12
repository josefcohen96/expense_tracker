"""PaperAccount: turns intents (deposit, buy, sell, rebalance) into ledger rows with every cost applied.

The same code prices a simulated trade and a seeded "real" one, so a shadow
strategy pays exactly the commissions, FX spread, slippage and capital gains
tax a real IBI order would. Phase 2's ShadowBroker persists what this produces.
"""
from __future__ import annotations

import math

import pandas as pd

from .config import (
    FEE_DEPOSIT,
    FEE_FX_SPREAD,
    FEE_MANAGEMENT,
    FEE_SLIPPAGE,
    IBI_COSTS,
    TAXABLE,
    CostModel,
    ProvidentFees,
    TaxModel,
)
from .ledger import Txn, cash_txn
from .tax import TaxLots

NO_COSTS = CostModel(0.0, 0.0, 0.0, 0.0, 0.0)


def _iso(ts) -> str:
    return pd.Timestamp(ts).isoformat()


class PaperAccount:
    def __init__(self, portfolio_id: str, portfolio_type: str, costs: CostModel = IBI_COSTS,
                 tax: TaxModel = TAXABLE, cpi: pd.Series | None = None) -> None:
        self.portfolio_id = portfolio_id
        self.portfolio_type = portfolio_type
        self.costs = costs
        self.tax = tax
        self.lots = TaxLots(tax, cpi)
        self.cash_ils = 0.0
        self.positions: dict[str, float] = {}
        self.currencies: dict[str, str] = {}
        self.txns: list[Txn] = []

    @classmethod
    def from_ledger(cls, ledger: pd.DataFrame, portfolio_id: str, portfolio_type: str,
                    costs: CostModel = IBI_COSTS, tax: TaxModel = TAXABLE,
                    cpi: pd.Series | None = None) -> PaperAccount:
        """Rebuild cash, positions and tax lots from saved rows (see ledger.enrich). `txns` starts empty."""
        acct = cls(portfolio_id, portfolio_type, costs, tax, cpi)
        for row in ledger.itertuples():
            acct.cash_ils += row.cash_delta_ils
            if row.action == "BUY":
                acct.lots.buy(row.asset_ticker, row.currency, row.quantity,
                              row.notional_ils + row.commission_ils, row.timestamp, row.fx_rate_usd_ils)
                acct.positions[row.asset_ticker] = acct.positions.get(row.asset_ticker, 0.0) + row.quantity
                acct.currencies[row.asset_ticker] = row.currency
            elif row.action == "SELL":
                acct.lots.sell(row.asset_ticker, row.quantity, row.notional_ils - row.commission_ils,
                               row.timestamp, row.fx_rate_usd_ils)
                acct.positions[row.asset_ticker] = acct.positions.get(row.asset_ticker, 0.0) - row.quantity
                if acct.positions[row.asset_ticker] <= 1e-9:
                    del acct.positions[row.asset_ticker]
        return acct

    # -- plumbing ---------------------------------------------------------
    def _post(self, txn: Txn) -> Txn:
        if self.cash_ils + txn.cash_delta_ils < -0.01:
            raise ValueError(
                f"{self.portfolio_id}: {txn.action} {txn.asset_ticker} needs "
                f"{-txn.cash_delta_ils:.2f} ILS, only {self.cash_ils:.2f} in cash"
            )
        self.cash_ils += txn.cash_delta_ils
        self.txns.append(txn)
        return txn

    def _cash(self, ts, action: str, amount: float, currency: str, fx: float, ticker: str | None = None) -> Txn:
        args = (_iso(ts), self.portfolio_id, self.portfolio_type, action, amount, currency, fx)
        return self._post(cash_txn(*args) if ticker is None else cash_txn(*args, ticker=ticker))

    def _frictions(self, ts, notional_ils: float, currency: str, fx: float) -> None:
        if currency == "USD" and self.costs.fx_spread_pct > 0:
            self._cash(ts, "FEE", notional_ils * self.costs.fx_spread_pct, "ILS", fx, FEE_FX_SPREAD)
        if self.costs.slippage_bps > 0:
            self._cash(ts, "FEE", notional_ils * self.costs.slippage_bps / 1e4, "ILS", fx, FEE_SLIPPAGE)

    # -- cash -------------------------------------------------------------
    def deposit(self, ts, amount: float, fx: float, currency: str = "ILS") -> Txn:
        return self._cash(ts, "DEPOSIT", amount, currency, fx)

    def withdraw(self, ts, amount: float, fx: float, currency: str = "ILS") -> Txn:
        return self._cash(ts, "WITHDRAWAL", amount, currency, fx)

    def fee(self, ts, label: str, amount_ils: float, fx: float) -> Txn:
        return self._cash(ts, "FEE", amount_ils, "ILS", fx, label)

    # -- trading ----------------------------------------------------------
    def _unit_cost_rate(self) -> float:
        return self.costs.fx_spread_pct + self.costs.slippage_bps / 1e4

    def affordable_quantity(self, budget_ils: float, price: float, currency: str, fx: float,
                            fractional: bool = False) -> float:
        """Largest quantity whose total cost (price + every friction) fits in `budget_ils`."""
        budget_ils = min(budget_ils, self.cash_ils)
        conv = fx if currency == "USD" else 1.0
        spread = self._unit_cost_rate() if currency == "USD" else self.costs.slippage_bps / 1e4
        unit = price * conv
        if unit <= 0 or budget_ils <= 0:
            return 0.0
        qty = budget_ils / (unit * (1 + spread + self.costs.commission_pct))
        if self.costs.commission_ils(qty * price, currency, fx) > qty * unit * self.costs.commission_pct + 1e-12:
            floor_fee = self.costs.commission_ils(1e-12, currency, fx)  # the minimum commission
            qty = (budget_ils - floor_fee) / (unit * (1 + spread))
        qty = max(qty, 0.0)
        return qty * (1 - 1e-9) if fractional else float(math.floor(qty + 1e-9))

    def buy(self, ts, ticker: str, quantity: float, price: float, currency: str, fx: float) -> Txn | None:
        if quantity <= 0:
            return None
        commission = self.costs.commission_ils(quantity * price, currency, fx)
        notional = quantity * price * (fx if currency == "USD" else 1.0)
        rate = self._unit_cost_rate() if currency == "USD" else self.costs.slippage_bps / 1e4
        total = notional * (1 + rate) + commission
        if total > self.cash_ils + 0.01:
            raise ValueError(
                f"{self.portfolio_id}: BUY {ticker} needs {total:.2f} ILS, only {self.cash_ils:.2f} in cash"
            )
        txn = self._post(Txn(_iso(ts), self.portfolio_id, self.portfolio_type, ticker, "BUY",
                             quantity, price, currency, fx, commission))
        self._frictions(ts, txn.notional_ils, currency, fx)
        self.lots.buy(ticker, currency, quantity, txn.notional_ils + commission, ts, fx)
        self.positions[ticker] = self.positions.get(ticker, 0.0) + quantity
        self.currencies[ticker] = currency
        return txn

    def sell(self, ts, ticker: str, quantity: float, price: float, currency: str, fx: float) -> Txn | None:
        quantity = min(quantity, self.positions.get(ticker, 0.0))
        if quantity <= 0:
            return None
        conv = fx if currency == "USD" else 1.0
        commission = self.costs.commission_ils(quantity * price, currency, fx)
        tax = self.lots.sell(ticker, quantity, quantity * price * conv - commission, ts, fx)
        txn = self._post(Txn(_iso(ts), self.portfolio_id, self.portfolio_type, ticker, "SELL",
                             quantity, price, currency, fx, commission, tax))
        self._frictions(ts, txn.notional_ils, currency, fx)
        self.positions[ticker] -= quantity
        if self.positions[ticker] <= 1e-9:
            del self.positions[ticker]
        return txn

    def dividend(self, ts, ticker: str, per_share: float, currency: str, fx: float) -> Txn | None:
        held = self.positions.get(ticker, 0.0)
        if held <= 0 or per_share <= 0:
            return None
        conv = fx if currency == "USD" else 1.0
        withheld = 0.0 if self.tax.deferred else held * per_share * conv * self.tax.dividend_withholding
        return self._post(Txn(_iso(ts), self.portfolio_id, self.portfolio_type, ticker, "DIVIDEND",
                              held, per_share, currency, fx, 0.0, withheld))

    def equity_ils(self, prices: dict[str, float], fx: float) -> float:
        total = self.cash_ils
        for ticker, qty in self.positions.items():
            total += qty * prices[ticker] * (fx if self.currencies[ticker] == "USD" else 1.0)
        return total

    def rebalance(self, ts, weights: dict[str, float], prices: dict[str, float], fx: float,
                  currencies: dict[str, str] | None = None, min_trade_pct: float = 0.02) -> list[Txn]:
        """Move to target weights (fractions of equity; the remainder stays in cash). Sells first."""
        currencies = {**self.currencies, **(currencies or {})}
        equity = self.equity_ils(prices, fx)
        done: list[Txn] = []
        targets: dict[str, float] = {}
        for ticker in {*self.positions, *weights}:
            conv = fx if currencies.get(ticker, "USD") == "USD" else 1.0
            targets[ticker] = math.floor(weights.get(ticker, 0.0) * equity / (prices[ticker] * conv))
        deltas = {t: targets[t] - self.positions.get(t, 0.0) for t in targets}

        def big_enough(ticker: str) -> bool:
            conv = fx if currencies.get(ticker, "USD") == "USD" else 1.0
            exits = targets[ticker] == 0 and self.positions.get(ticker, 0.0) > 0
            return exits or abs(deltas[ticker]) * prices[ticker] * conv >= min_trade_pct * equity

        for ticker in sorted(t for t, d in deltas.items() if d < 0 and big_enough(t)):
            txn = self.sell(ts, ticker, -deltas[ticker], prices[ticker], currencies[ticker], fx)
            if txn:
                done.append(txn)
        for ticker in sorted(t for t, d in deltas.items() if d > 0 and big_enough(t)):
            ccy = currencies.get(ticker, "USD")
            conv = fx if ccy == "USD" else 1.0
            qty = min(deltas[ticker],
                      self.affordable_quantity(deltas[ticker] * prices[ticker] * conv * 1.02, prices[ticker], ccy, fx))
            txn = self.buy(ts, ticker, qty, prices[ticker], ccy, fx)
            if txn:
                done.append(txn)
        return done


# -- provident fund -----------------------------------------------------------

def provident_account(portfolio_id: str, tax: TaxModel) -> PaperAccount:
    """A fund account: units bought at NAV with no broker costs; fees come from `ProvidentFees`."""
    return PaperAccount(portfolio_id, "PROVIDENT", NO_COSTS, tax)


def provident_deposit(account: PaperAccount, ts, amount_ils: float, fund_ticker: str, nav: float, fx: float,
                      fees: ProvidentFees) -> None:
    """Deposit, pay the deposit fee, and buy fund units with what is left."""
    account.deposit(ts, amount_ils, fx)
    if fees.deposit_fee_pct > 0:
        account.fee(ts, FEE_DEPOSIT, amount_ils * fees.deposit_fee_pct, fx)
    account.buy(ts, fund_ticker, account.cash_ils / nav * (1 - 1e-12), nav, "ILS", fx)


def provident_management_fee(account: PaperAccount, ts, fund_ticker: str, nav: float, fx: float,
                             fees: ProvidentFees, year_fraction: float = 1 / 12) -> float:
    """Accrue the management fee for a period: redeem units worth the fee and book it. Returns the fee."""
    units = account.positions.get(fund_ticker, 0.0)
    fee = units * nav * fees.management_fee_pct * year_fraction
    if fee <= 0:
        return 0.0
    account.sell(ts, fund_ticker, fee / nav, nav, "ILS", fx)
    account.fee(ts, FEE_MANAGEMENT, min(fee, account.cash_ils), fx)
    return fee
