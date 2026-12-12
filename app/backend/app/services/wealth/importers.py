"""Ingestion adapters: IBI Spark transaction exports and provident-fund statements.

IBI: the export's exact headers vary, so columns are matched by alias (Hebrew
and English) and any of them can be pinned with an explicit `mapping`
({canonical name: header in the file}). An import is all-or-nothing: if any row
cannot be read, nothing is written and the problems are returned.

Provident: a statement gives a balance, not trades. Each one is turned into
ledger rows by pricing the fund with an implied unit value (NAV) so that
units x NAV reproduces the reported balance exactly.
"""
from __future__ import annotations

import io
import json
import re
import sqlite3
from dataclasses import dataclass, field

import pandas as pd

from .broker import NO_COSTS, PaperAccount
from .config import CASH_TICKER, FEE_DEPOSIT, FEE_MANAGEMENT, FX_TICKER, TAX_DEFERRED, ProvidentFees
from .ledger import Txn, ensure_portfolio, insert_txns, load_ledger
from .market import load_prices, store_prices

IBI_ALIASES: dict[str, list[str]] = {
    "timestamp": ["timestamp", "date", "trade date", "תאריך", "תאריך ביצוע", "תאריך עסקה", "תאריך פעולה"],
    "action": ["action", "type", "סוג פעולה", "פעולה", "סוג עסקה", "סוג תנועה"],
    "ticker": ["ticker", "symbol", "asset", "asset_ticker", "סימול", "סימבול", "נייר", "שם נייר", "שם הנייר"],
    "quantity": ["quantity", "qty", "shares", "כמות"],
    "price": ["price", "price_native", "שער", "מחיר", "שער ביצוע"],
    "currency": ["currency", "מטבע"],
    "fx": ["fx", "fx rate", "fx_rate_usd_ils", "שער המרה", "שער דולר", "שער מטבע"],
    "commission": ["commission", "fee", "עמלה", "עמלות"],  # in the row's own currency
    "commission_ils": ["commission_ils", "עמלה בשקלים", "עמלה בשח"],
    "tax": ["tax", "tax_withheld_ils", "מס", "מס שנוכה", "ניכוי מס", "מס במקור"],  # ILS
    "amount": ["amount", "total", "סכום", "תמורה", "סכום הפעולה"],
}

ACTION_ALIASES: dict[str, list[str]] = {
    "BUY": ["buy", "b", "קניה", "קנייה", "קניה חול", "קנייה חול", "קניה רצף", "קנייה רצף"],
    "SELL": ["sell", "s", "מכירה", "מכירה חול", "מכירה רצף"],
    "DEPOSIT": ["deposit", "הפקדה", "העברה נכנסת", "הפקדת מזומן"],
    "WITHDRAWAL": ["withdrawal", "withdraw", "משיכה", "העברה יוצאת", "משיכת מזומן"],
    "DIVIDEND": ["dividend", "div", "דיבידנד", "דיבידנד חול", "ריבית"],
    "FEE": ["fee", "עמלה", "דמי ניהול", "דמי טיפול", "דמי שמירה", "עמלת המרה"],
}

CURRENCY_ALIASES = {
    "USD": ["usd", "$", "דולר", "דולר ארהב", 'דולר ארה"ב', "us dollar"],
    "ILS": ["ils", "nis", "₪", "שקל", "שקל חדש", 'ש"ח', "שח"],
}

_ACTIONS = {alias: action for action, names in ACTION_ALIASES.items() for alias in names}
_CURRENCIES = {alias: code for code, names in CURRENCY_ALIASES.items() for alias in names}


@dataclass
class ImportResult:
    inserted: int = 0
    duplicates: int = 0
    errors: list[str] = field(default_factory=list)
    tickers: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text).replace("﻿", "").replace("״", '"').strip().lower())


def read_table(content: bytes, filename: str) -> pd.DataFrame:
    """CSV (UTF-8 or Windows-1255), Excel or JSON records -> a frame of strings."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xls")):
        return pd.read_excel(io.BytesIO(content), dtype=str)
    if name.endswith(".json"):
        return pd.DataFrame(json.loads(content.decode("utf-8-sig"))).astype(str)
    for encoding in ("utf-8-sig", "cp1255"):
        try:
            return pd.read_csv(io.StringIO(content.decode(encoding)), dtype=str, sep=None, engine="python")
        except UnicodeDecodeError:
            continue
    raise ValueError("could not decode the file as UTF-8 or Windows-1255")


def resolve_columns(columns, aliases: dict[str, list[str]], mapping: dict[str, str] | None = None) -> dict[str, str]:
    """canonical name -> the file's header, by explicit mapping first, then by alias."""
    by_norm = {_norm(c): c for c in columns}
    found: dict[str, str] = {}
    for canonical, header in (mapping or {}).items():
        if _norm(header) not in by_norm:
            raise ValueError(f"mapped column {header!r} is not in the file")
        found[canonical] = by_norm[_norm(header)]
    for canonical, names in aliases.items():
        if canonical not in found:
            hit = next((by_norm[_norm(n)] for n in names if _norm(n) in by_norm), None)
            if hit is not None:
                found[canonical] = hit
    return found


def _number(raw) -> float | None:
    if raw is None:
        return None
    text = re.sub(r"[,\s₪$]", "", str(raw))
    if text in ("", "nan", "none", "-"):
        return None
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    return float(text)


def _timestamp(raw) -> pd.Timestamp:
    text = str(raw).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return pd.Timestamp(text)
    return pd.to_datetime(text, dayfirst=True)  # Israeli exports are day-first


def _fx_on(fx: pd.Series, when: pd.Timestamp) -> float:
    known = fx.loc[:when.normalize()]
    if known.empty:
        raise ValueError(f"no USD/ILS rate in the file or the cache for {when.date()}")
    return float(known.iloc[-1])


def parse_ibi(frame: pd.DataFrame, portfolio_id: str, fx: pd.Series,
              mapping: dict[str, str] | None = None) -> tuple[list[Txn], list[str]]:
    """Rows of an IBI export -> ledger rows + the problems found (1-based file rows)."""
    cols = resolve_columns(frame.columns, IBI_ALIASES, mapping)
    missing = [c for c in ("timestamp", "action") if c not in cols]
    if missing:
        return [], [f"missing column(s) {missing}; found {list(frame.columns)}"]
    txns, errors = [], []
    for n, row in enumerate(frame.to_dict("records"), start=2):
        def cell(name, row=row):
            raw = row.get(cols[name]) if name in cols else None
            return None if raw is None or pd.isna(raw) or str(raw).strip() in ("", "nan") else raw

        try:
            raw_action = _norm(cell("action") or "")
            action = _ACTIONS.get(raw_action) or (raw_action.upper() if raw_action.upper() in ACTION_ALIASES else None)
            if action is None:
                raise ValueError(f"unknown action {cell('action')!r}")
            when = _timestamp(cell("timestamp"))
            is_trade = action in ("BUY", "SELL")
            raw_ccy = _norm(cell("currency")) if cell("currency") is not None else ""
            currency = _CURRENCIES.get(raw_ccy) or ("USD" if is_trade or action == "DIVIDEND" else "ILS")
            if raw_ccy and raw_ccy not in _CURRENCIES:
                raise ValueError(f"unknown currency {cell('currency')!r}")
            rate = _number(cell("fx")) or _fx_on(fx, when)
            conv = rate if currency == "USD" else 1.0
            quantity, price, amount = _number(cell("quantity")), _number(cell("price")), _number(cell("amount"))
            ticker = cell("ticker")
            ticker = None if ticker is None else str(ticker).strip().upper()
            if is_trade or (action == "DIVIDEND" and quantity and price):
                if not ticker or not quantity or price is None:
                    raise ValueError("a trade needs ticker, quantity and price")
                quantity, price = abs(quantity), abs(price)
            else:
                money = amount if amount is not None else (quantity or 0) * (price if price is not None else 1)
                if not money:
                    raise ValueError("no amount")
                quantity, price = abs(money), 1.0
                if action in ("DEPOSIT", "WITHDRAWAL"):
                    ticker = CASH_TICKER
                ticker = ticker or ("BROKER_FEE" if action == "FEE" else CASH_TICKER)
            commission = abs(_number(cell("commission_ils")) or 0.0) + abs(_number(cell("commission")) or 0.0) * conv
            txns.append(Txn(when.isoformat(), portfolio_id, "REAL", ticker, action, quantity, price, currency,
                            rate, commission, abs(_number(cell("tax")) or 0.0)))
        except Exception as exc:  # one bad row must name itself, not abort the parse
            errors.append(f"row {n}: {exc}")
    return txns, errors


class FxUnavailable(RuntimeError):
    """The file's dates have no USD/ILS rate, in the file or the cache, and none could be fetched."""


def ensure_fx_cover(conn: sqlite3.Connection, frame: pd.DataFrame,
                    mapping: dict[str, str] | None = None) -> None:
    """Before an IBI import: make sure USD/ILS is cached back to the file's earliest date.

    Every IBI row is priced at the day's rate, so a first import on an empty database
    fetches `USDILS=X` from a week before that date. Raises FxUnavailable when the
    rate still is not there and the file brings no fx column of its own.
    """
    from .market import cached_range, refresh

    cols = resolve_columns(frame.columns, IBI_ALIASES, mapping)
    if "timestamp" not in cols:
        return  # parse_ibi reports the missing column
    days = []
    for raw in frame[cols["timestamp"]]:
        try:
            days.append(_timestamp(raw).normalize())
        except Exception:  # a bad date is reported row by row by parse_ibi
            continue
    if not days:
        return
    earliest = min(days)

    def covered() -> bool:
        have = cached_range(conn, FX_TICKER)
        return have is not None and pd.Timestamp(have[0]) <= earliest

    if covered():
        return
    try:
        refresh(conn, [], (earliest - pd.Timedelta(days=7)).date())
    except Exception:  # network / Yahoo failure: decided below
        pass
    if not covered() and "fx" not in cols:
        raise FxUnavailable(f"no USD/ILS rate for {earliest.date()}")


def _key(t) -> tuple:
    return (pd.Timestamp(t["timestamp"]).isoformat(), t["asset_ticker"], t["action"],
            round(float(t["quantity"]), 6), round(float(t["price_native"]), 6))


def import_ibi(conn: sqlite3.Connection, content: bytes, filename: str, portfolio_id: str = "ibi-spark",
               name: str = "IBI Spark (Self-Directed)", mapping: dict[str, str] | None = None) -> ImportResult:
    """Read an IBI export and append the rows not already in the ledger."""
    fx = load_prices(conn, [FX_TICKER])[FX_TICKER].dropna()
    txns, errors = parse_ibi(read_table(content, filename), portfolio_id, fx, mapping)
    if errors:
        return ImportResult(errors=errors)
    existing = load_ledger(conn, portfolio_id)
    seen = {_key(r) for r in existing.to_dict("records")}
    fresh = [t for t in txns if _key(t.__dict__) not in seen]
    ensure_portfolio(conn, portfolio_id, name, "REAL")
    insert_txns(conn, fresh)
    conn.commit()
    tickers = sorted({t.asset_ticker for t in fresh if t.action in ("BUY", "SELL")})
    return ImportResult(inserted=len(fresh), duplicates=len(txns) - len(fresh), tickers=tickers)


# -- provident fund -----------------------------------------------------------

PROVIDENT_ALIASES: dict[str, list[str]] = {
    "date": ["date", "month", "תאריך", "חודש", "תאריך דיווח"],
    "balance": ["balance", "יתרה", "יתרה צבורה", "צבירה"],
    "deposit": ["deposit", "deposits", "הפקדה", "הפקדות"],
    "management_fee": ["management_fee", "mgmt_fee", "דמי ניהול מצבירה", "דמי ניהול"],
    "deposit_fee": ["deposit_fee", "דמי ניהול מהפקדה"],
}


@dataclass(frozen=True)
class Statement:
    date: str
    balance: float
    deposit: float = 0.0
    management_fee: float | None = None  # ILS charged since the previous statement; None = estimate
    deposit_fee: float | None = None  # ILS taken from the deposit; None = estimate


def parse_statements(frame: pd.DataFrame, mapping: dict[str, str] | None = None) -> list[Statement]:
    cols = resolve_columns(frame.columns, PROVIDENT_ALIASES, mapping)
    if "date" not in cols or "balance" not in cols:
        raise ValueError(f"a statement needs date and balance columns; found {list(frame.columns)}")
    out = []
    for row in frame.to_dict("records"):
        def cell(name, row=row):
            return _number(row.get(cols[name])) if name in cols else None

        out.append(Statement(_timestamp(row[cols["date"]]).isoformat(), cell("balance") or 0.0,
                             cell("deposit") or 0.0, cell("management_fee"), cell("deposit_fee")))
    return sorted(out, key=lambda s: s.date)


def import_statements(conn: sqlite3.Connection, statements: list[Statement], portfolio_id: str = "harel-gemel",
                      name: str = "Harel Kupat Gemel", fund_ticker: str = "HAREL.GEMEL",
                      fees: ProvidentFees | None = None) -> ImportResult:
    """Append provident statements newer than the portfolio's last row.

    Per statement, with B = reported balance, D = deposit, f_d / f_m = deposit
    and management fee: the implied NAV makes the units held before it worth
    B - (D - f_d) + f_m; the management fee is then redeemed, and the net
    deposit buys units - leaving exactly B.
    """
    fees = fees or ProvidentFees()
    ledger = load_ledger(conn, portfolio_id)
    if len(ledger) and ledger["portfolio_type"].iloc[0] != "PROVIDENT":
        raise ValueError(f"{portfolio_id!r} is not a provident portfolio")
    last = ledger["timestamp"].max() if len(ledger) else None
    account = PaperAccount.from_ledger(ledger, portfolio_id, "PROVIDENT", NO_COSTS, TAX_DEFERRED)
    fx = load_prices(conn, [FX_TICKER])[FX_TICKER].dropna()
    known_nav = load_prices(conn, [fund_ticker])[fund_ticker].dropna()
    nav = float(known_nav.iloc[-1]) if len(known_nav) else 100.0
    previous = pd.Timestamp(last) if last is not None else None
    result, navs = ImportResult(), {}
    for s in sorted(statements, key=lambda s: s.date):
        when = pd.Timestamp(s.date)
        if last is not None and when <= last:
            result.duplicates += 1
            continue
        try:
            rate = _fx_on(fx, when)
        except ValueError:
            rate = float(fx.iloc[0]) if len(fx) else 3.7  # ILS-only rows: the rate is informational
        units = account.positions.get(fund_ticker, 0.0)
        deposit_fee = s.deposit_fee if s.deposit_fee is not None else s.deposit * fees.deposit_fee_pct
        net_deposit = s.deposit - deposit_fee
        if units > 0:
            if s.management_fee is not None:
                management_fee = s.management_fee
            else:
                years = max((when - previous).days, 0) / 365.0 if previous is not None else 1 / 12
                management_fee = (s.balance - net_deposit) * fees.management_fee_pct * years
            nav = (s.balance - net_deposit + management_fee) / units
            if nav <= 0:
                result.errors.append(f"{s.date}: balance {s.balance} is not consistent with deposit {s.deposit}")
                break
            if management_fee > 0:
                account.sell(when, fund_ticker, management_fee / nav, nav, "ILS", rate)
                account.fee(when, FEE_MANAGEMENT, min(management_fee, account.cash_ils), rate)
        elif s.deposit <= 0:
            s = Statement(s.date, s.balance, s.balance, s.management_fee, 0.0)  # opening balance = first deposit
            deposit_fee, net_deposit = 0.0, s.balance
        if s.deposit > 0:
            account.deposit(when, s.deposit, rate)
            if deposit_fee > 0:
                account.fee(when, FEE_DEPOSIT, deposit_fee, rate)
            account.buy(when, fund_ticker, account.cash_ils / nav * (1 - 1e-12), nav, "ILS", rate)
        navs[when.normalize()] = nav
        previous = when
    if result.errors:
        return result
    ensure_portfolio(conn, portfolio_id, name, "PROVIDENT")
    result.inserted = insert_txns(conn, account.txns)
    if navs:
        store_prices(conn, fund_ticker, pd.Series(navs))
    conn.commit()
    result.tickers = [fund_ticker]
    return result
