"""The ledger: one row shape for every portfolio, and its cash semantics.

Cash convention: every portfolio keeps a single cash balance in ILS. A row's
notional is ``quantity * price_native`` in ``currency``, converted to ILS at the
row's own ``fx_rate_usd_ils``.

    action      cash effect (ILS)                      position
    DEPOSIT     + notional - commission                 -
    WITHDRAWAL  - notional - commission - tax           -
    BUY         - notional - commission                 + quantity
    SELL        + notional - commission - tax           - quantity
    DIVIDEND    + notional - tax                        -
    FEE         - notional                              -

DEPOSIT / WITHDRAWAL are the only external cash flows. FEE rows carry every
friction that is not a broker commission (FX spread, slippage, management
fees), named in ``asset_ticker``.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass

import pandas as pd

from .config import ACTIONS, CASH_TICKER, CURRENCIES, PORTFOLIO_TYPES

COLUMNS = [
    "timestamp", "portfolio_id", "portfolio_type", "asset_ticker", "action", "quantity",
    "price_native", "currency", "fx_rate_usd_ils", "commission_ils", "tax_withheld_ils", "basis_ils",
]

_CASH_SIGN = {"DEPOSIT": 1, "WITHDRAWAL": -1, "BUY": -1, "SELL": 1, "DIVIDEND": 1, "FEE": -1}
_POSITION_SIGN = {"BUY": 1, "SELL": -1}
_FLOW_SIGN = {"DEPOSIT": 1, "WITHDRAWAL": -1}


@dataclass(frozen=True)
class Txn:
    timestamp: str  # ISO 8601
    portfolio_id: str
    portfolio_type: str
    asset_ticker: str
    action: str
    quantity: float
    price_native: float
    currency: str
    fx_rate_usd_ils: float
    commission_ils: float = 0.0
    tax_withheld_ils: float = 0.0
    # Tax cost of a BUY when it is not what was paid (an opening position taken from a statement).
    basis_ils: float | None = None

    def __post_init__(self) -> None:
        if self.portfolio_type not in PORTFOLIO_TYPES:
            raise ValueError(f"unknown portfolio_type {self.portfolio_type!r}")
        if self.action not in ACTIONS:
            raise ValueError(f"unknown action {self.action!r}")
        if self.currency not in CURRENCIES:
            raise ValueError(f"unknown currency {self.currency!r}")
        if self.quantity < 0 or self.price_native < 0:
            raise ValueError("quantity and price_native must be non-negative; the action carries the sign")
        if self.fx_rate_usd_ils <= 0:
            raise ValueError("fx_rate_usd_ils must be positive")
        if self.commission_ils < 0 or self.tax_withheld_ils < 0:
            raise ValueError("commission_ils and tax_withheld_ils must be non-negative")
        if self.basis_ils is not None and self.basis_ils < 0:
            raise ValueError("basis_ils must be non-negative")

    @property
    def notional_ils(self) -> float:
        conv = self.fx_rate_usd_ils if self.currency == "USD" else 1.0
        return self.quantity * self.price_native * conv

    @property
    def cash_delta_ils(self) -> float:
        return _CASH_SIGN[self.action] * self.notional_ils - self.commission_ils - self.tax_withheld_ils


def cash_txn(timestamp: str, portfolio_id: str, portfolio_type: str, action: str, amount: float,
             currency: str, fx: float, ticker: str = CASH_TICKER) -> Txn:
    """A DEPOSIT / WITHDRAWAL / FEE row for a plain amount of money."""
    return Txn(timestamp, portfolio_id, portfolio_type, ticker, action, amount, 1.0, currency, fx)


def ensure_portfolio(conn: sqlite3.Connection, portfolio_id: str, name: str, portfolio_type: str,
                     description: str = "") -> None:
    conn.execute(
        "INSERT INTO wealth_portfolios (id, name, portfolio_type, description) VALUES (?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description",
        (portfolio_id, name, portfolio_type, description),
    )


def insert_txns(conn: sqlite3.Connection, txns: Iterable[Txn]) -> int:
    rows = [tuple(asdict(t)[c] for c in COLUMNS) for t in txns]
    conn.executemany(
        f"INSERT INTO wealth_transactions ({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})", rows
    )
    return len(rows)


def to_frame(txns: Iterable[Txn]) -> pd.DataFrame:
    frame = pd.DataFrame([asdict(t) for t in txns], columns=COLUMNS)
    frame.insert(0, "id", range(1, len(frame) + 1))
    return enrich(frame)


def load_ledger(conn: sqlite3.Connection, portfolio_id: str | None = None) -> pd.DataFrame:
    sql = f"SELECT id,{','.join(COLUMNS)} FROM wealth_transactions"
    params: tuple = ()
    if portfolio_id is not None:
        sql += " WHERE portfolio_id = ?"
        params = (portfolio_id,)
    return enrich(pd.read_sql_query(sql, conn, params=params))


def lot_cost(row) -> float:
    """Cost of the tax lot a BUY row opens: its basis when the row carries one, else what was paid."""
    basis = getattr(row, "basis_ils", None)
    if basis is not None and not pd.isna(basis):
        return float(basis)
    return row.notional_ils + row.commission_ils


def enrich(frame: pd.DataFrame) -> pd.DataFrame:
    """Sort chronologically and add the derived ILS columns every engine reads."""
    frame = frame.copy()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"])
    frame = frame.sort_values(["timestamp", "id"], kind="stable").reset_index(drop=True)
    conv = frame["fx_rate_usd_ils"].where(frame["currency"] == "USD", 1.0)
    notional = frame["quantity"] * frame["price_native"] * conv
    frame["day"] = frame["timestamp"].dt.normalize()
    frame["notional_ils"] = notional
    frame["cash_delta_ils"] = (
        frame["action"].map(_CASH_SIGN) * notional - frame["commission_ils"] - frame["tax_withheld_ils"]
    )
    frame["position_delta"] = frame["action"].map(_POSITION_SIGN).fillna(0.0) * frame["quantity"]
    frame["flow_ils"] = frame["action"].map(_FLOW_SIGN).fillna(0.0) * notional
    frame["fee_ils"] = frame["commission_ils"] + notional.where(frame["action"] == "FEE", 0.0)
    frame["tax_ils"] = frame["tax_withheld_ils"]
    return frame
