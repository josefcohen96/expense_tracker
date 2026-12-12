"""IBI monthly PDF statement → the IBI portfolio, reconciled to the statement's own total.

    lines = extract_lines(pdf_bytes)          # pypdf, imported lazily
    st = parse_statement(lines)               # pure: holdings, cash, rate, dividends, fees
    result = import_statement(conn, st, "ibi-spark", "תיק IBI")

pypdf returns Hebrew in visual (reversed) order, so every keyword is matched both
ways and a date inside Hebrew text is read reversed too. Only lines starting with
a digit carry data: page 1 holds the holdings (one line each, then the total), the
following pages the month's movements.

IBI's page background can carry the text of another, old statement (a leftover in
their template, repeated on every page). Its lines look like data, so a line only
counts when it belongs to this statement: a holdings line's share of the portfolio
must match its value against the statement's total, and a movement must be dated
inside the statement's period. The rest is dropped silently — but the lines kept
must add up to 100% of the portfolio, or the statement is refused.

A statement settles on its own date, wherever that falls in the ledger. A *closing
row* is a BUY / SELL / DEPOSIT / WITHDRAWAL stamped at exactly noon — what a
statement writes to open or close the books; DIVIDEND / FEE rows are facts and
are never deleted. Closing rows already on the statement's day are replaced (a
re-upload repairs the day), then the statement is placed:

- `opening` (empty ledger) and `start` (rows only after it): it opens the
  portfolio — a deposit of the total, one BUY per security at the statement price
  with the statement's own cost as `basis_ils`; its movement lines are ignored.
- `between` (rows before and after) and `latest` (rows only before): it adds the
  month's dividends and fees, then closes whatever the ledger cannot explain — a
  position change becomes a trade at the statement price, a cash gap a deposit or
  withdrawal — so the portfolio is worth the statement's total on its date. Those
  closing rows come back as `estimated`.

With rows after it (`start`, `between`), the next statement day N (the first later
day with closing rows) is *re-closed*: its closing rows are rewritten so positions
and cash after N are exactly what they were, and nothing after N moves. Rows after
it with no later statement day (only CSV trades) cannot be re-closed: refused.
"""
from __future__ import annotations

import io
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from .config import FX_TICKER
from .ledger import Txn, cash_txn, ensure_portfolio, insert_txns, load_ledger
from .market import load_fx, load_prices, store_prices

ACCOUNT_FEE = "ACCOUNT_FEE"
USD_CASH_PAPER = "00099028"
STATEMENT_HOUR = 12  # every statement row is timestamped at noon of its day
INVARIANT_TOLERANCE = 0.05
MOVEMENT_WINDOW_DAYS = 62  # a movement older than this before the statement date is not this statement's

KW_STATEMENT = "מצב חשבונך"
KW_TOTAL = 'סה"כ'
KW_CASH = "יתרה כספית"
KW_RECEIVABLE = "דיבידנד/ריבית"
KW_DIVIDEND = "הפ/דיב"
KW_FOREIGN_TAX = "מש/מסח"
KW_ISRAELI_TAX = "מש/מס"
KW_ACCOUNT_FEE = "ד.טפול"

_NUMBER = re.compile(r"^-?\d[\d,]*(?:\.\d+)?$")
_MOVE_DATE = re.compile(r"^\d{2}/\d{2}/\d{2}$")
_FULL_DATE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")


class StatementError(ValueError):
    """Not an IBI monthly statement (or not one this parser can read)."""


class NoLaterStatement(ValueError):
    """Rows exist after the statement date, but no later statement day to re-close against."""

    def __init__(self, when: pd.Timestamp) -> None:
        super().__init__(f"after {when.date()} the portfolio has only file trades, no statement day")
        self.date = when


@dataclass(frozen=True)
class Holding:
    ticker: str
    name: str
    paper: str
    quantity: float
    price: float  # in the currency unit (the statement prints 1/100 of it)
    currency: str
    cost_ils: float
    value_ils: float


@dataclass
class Dividend:
    date: pd.Timestamp
    ticker: str
    fx: float
    gross_usd: float = 0.0
    tax_usd: float = 0.0


@dataclass(frozen=True)
class Fee:
    date: pd.Timestamp
    amount_ils: float


@dataclass
class Statement:
    date: pd.Timestamp
    fx: float | None
    total_ils: float
    holdings: list[Holding] = field(default_factory=list)
    dividends: list[Dividend] = field(default_factory=list)
    fees: list[Fee] = field(default_factory=list)
    unparsed: list[str] = field(default_factory=list)

    @property
    def cash_ils(self) -> float:
        """One ILS cash balance: everything in the total that is not a security."""
        return self.total_ils - sum(h.value_ils for h in self.holdings)


# -- reading the PDF ------------------------------------------------------------

def extract_lines(pdf_bytes: bytes) -> list[str]:
    """Every text line of every page (pypdf, imported here so the app never loads it at start)."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        lines: list[str] = []
        for page in reader.pages:
            lines.extend((page.extract_text() or "").splitlines())
    except Exception as exc:  # pypdf raises many kinds of errors on a broken file
        raise ValueError(f"unreadable PDF: {exc}") from exc
    return lines


# -- parsing --------------------------------------------------------------------

def _has(line: str, keyword: str) -> bool:
    return keyword in line or keyword[::-1] in line


def _number(token: str) -> float:
    return float(token.replace(",", "").replace("−", "-"))


def _is_number(token: str) -> bool:
    return bool(_NUMBER.match(token.replace("−", "-")))


def _statement_date(line: str) -> pd.Timestamp | None:
    for text in (line, line[::-1]):
        for day, month, year in _FULL_DATE.findall(text):
            try:
                return pd.Timestamp(datetime(int(year), int(month), int(day)))
            except ValueError:
                continue
    return None


def _move_date(token: str) -> pd.Timestamp:
    day, month, year = token.split("/")
    return pd.Timestamp(datetime(2000 + int(year), int(month), int(day)))


def _leading_numbers(tokens: list[str]) -> tuple[list[float], list[str]]:
    nums: list[float] = []
    for i, token in enumerate(tokens):
        if not _is_number(token):
            return nums, tokens[i:]
        nums.append(_number(token))
    return nums, []


def ticker_of(name: str, paper: str) -> str:
    """`COCA-COLA (KO)` → KO, `TAIWAN SEMI(TSM` → TSM, `ZS US` → ZS, else `IL-<paper no.>`."""
    found = re.search(r"\(([A-Z0-9.\-]+)\)?", name)
    if found:
        return found.group(1)
    tokens = name.split()
    for i, token in enumerate(tokens):
        if token == "US" and i > 0 and re.fullmatch(r"[A-Z0-9.\-]+", tokens[i - 1]):
            return tokens[i - 1]
    return f"IL-{paper}"


def _movement_ticker(text: str) -> str | None:
    tokens = text.split()
    for i, token in enumerate(tokens):
        if token == "US" and i > 0 and re.fullmatch(r"[A-Z0-9.\-]+", tokens[i - 1]):
            return tokens[i - 1]
    return None


def _is_tax_paper(paper: str) -> bool:
    return paper.startswith(("0999", "999"))


def _header(lines: list[str]) -> tuple[pd.Timestamp | None, float | None]:
    """The statement's date and total: the two lines everything else is checked against."""
    date = total = None
    for raw in lines:
        line = raw.strip()
        if date is None and _has(line, KW_STATEMENT):
            date = _statement_date(line)
        elif line and line[0].isdigit() and _has(line, KW_TOTAL):
            nums, _rest = _leading_numbers(line.split())
            if nums:
                total = nums[-1]
    return date, total


def parse_statement(lines: list[str]) -> Statement:
    """Pure: the statement's date, USD rate, total, holdings, dividends and fees."""
    date, total = _header(lines)
    if date is None or total is None:
        raise StatementError("not an IBI monthly statement")
    earliest = date - pd.Timedelta(days=MOVEMENT_WINDOW_DAYS)

    def ours(nums: list[float]) -> bool:
        """A holdings-table line opens with its share (%) and value: they must agree with the total."""
        return len(nums) >= 2 and abs(nums[1] - nums[0] * total / 100) <= total * 1e-4 + 0.02

    fx = None
    shares = 0.0  # of the lines kept: they must make up the whole portfolio
    raw_holdings: list[tuple[str, str, float, float, float, float]] = []  # name, paper, qty, price, cost, value
    dividends: dict[tuple[pd.Timestamp, str], Dividend] = {}
    fees: list[Fee] = []
    unparsed: list[str] = []

    for raw in lines:
        line = raw.strip()
        if not line or not line[0].isdigit():
            continue
        tokens = line.split()
        if not _MOVE_DATE.match(tokens[0]) and not _is_number(tokens[0]):
            continue  # a numbered note ("1.", "12.") in the statement's small print

        if _MOVE_DATE.match(tokens[0]):  # a movement line
            try:
                if not earliest < _move_date(tokens[-1]) <= date:
                    continue  # another period's: not this statement
            except ValueError:
                pass
            if len(tokens) < 9 or not all(_is_number(t) for t in tokens[1:6]):
                unparsed.append(raw)
                continue
            _balance, _commission, amount, rate, quantity = (_number(t) for t in tokens[1:6])
            paper, executed = tokens[-2], tokens[-1]
            text = " ".join(tokens[6:-2])
            if _is_tax_paper(paper):
                continue
            try:
                when = _move_date(executed)
            except ValueError:
                unparsed.append(raw)
                continue
            if _has(text, KW_ACCOUNT_FEE):
                fees.append(Fee(when, abs(amount)))
                continue
            ticker = _movement_ticker(text)
            kind = ("DIV" if _has(text, KW_DIVIDEND)
                    else "TAX" if _has(text, KW_FOREIGN_TAX) or _has(text, KW_ISRAELI_TAX) else None)
            if kind is None or ticker is None or rate <= 0:
                unparsed.append(raw)
                continue
            entry = dividends.setdefault((when, ticker), Dividend(when, ticker, round(rate / 100, 6)))
            if kind == "DIV":
                entry.gross_usd += abs(quantity)
                entry.fx = round(rate / 100, 6)
            else:
                entry.tax_usd += abs(quantity)
            continue

        if _has(line, KW_TOTAL):
            continue
        nums, rest = _leading_numbers(tokens)
        if not ours(nums):
            continue  # another statement's holdings table
        shares += nums[0]
        if _has(line, KW_CASH) or _has(line, KW_RECEIVABLE):
            continue  # money: part of the cash the total implies
        if not rest or not rest[-1].isdigit():
            unparsed.append(raw)
            continue
        paper = rest[-1]
        if paper == USD_CASH_PAPER:
            if len(nums) >= 4 and nums[3] > 0:
                fx = round(nums[3] / 100, 6)
            continue
        if _is_tax_paper(paper):
            continue
        if len(nums) != 5:
            unparsed.append(raw)
            continue
        _share, value, cost, price, quantity = nums
        raw_holdings.append((" ".join(rest[:-1]), paper, quantity, price / 100, cost, value))

    if abs(shares - 100) > 1:  # the total was misread, or the table is not this statement's
        raise StatementError(f"the holdings table covers {shares:.2f}% of the statement's total")
    if fx is None:  # no USD cash line: the rate any dollar holding implies
        ratios = sorted(value / (qty * price) for _n, _p, qty, price, _c, value in raw_holdings if qty * price > 0)
        dollar = [r for r in ratios if r > 1.5]
        if dollar:
            fx = dollar[len(dollar) // 2]

    holdings = []
    for name, paper, quantity, price, cost, value in raw_holdings:
        native = quantity * price
        if native <= 0:
            continue
        ratio = value / native
        currency = "USD" if fx and abs(ratio / fx - 1) < abs(ratio - 1) else "ILS"
        holdings.append(Holding(ticker_of(name, paper), name, paper, quantity, price, currency, cost, value))
    return Statement(date, fx, total, holdings, list(dividends.values()), fees, unparsed)


# -- importing ----------------------------------------------------------------------

CLOSING_ACTIONS = ("BUY", "SELL", "DEPOSIT", "WITHDRAWAL")
QUANTITY_TOLERANCE = 1e-6


def _at_noon(day: pd.Timestamp) -> pd.Timestamp:
    return day.normalize() + pd.Timedelta(hours=STATEMENT_HOUR)


def _iso(ts: pd.Timestamp) -> str:
    return ts.isoformat()


def _is_closing(rows: pd.DataFrame) -> pd.Series:
    """BUY / SELL / DEPOSIT / WITHDRAWAL stamped at exactly noon: what a statement writes."""
    at_noon = rows["timestamp"] == rows["timestamp"].dt.normalize() + pd.Timedelta(hours=STATEMENT_HOUR)
    return rows["action"].isin(CLOSING_ACTIONS) & at_noon


def _state(rows: pd.DataFrame, extra: list[Txn] = ()) -> tuple[dict[str, float], float]:
    """Quantity per ticker (non-zero only) and ILS cash after `rows` plus `extra`."""
    qty = {t: float(q) for t, q in rows.groupby("asset_ticker")["position_delta"].sum().items()}
    cash = float(rows["cash_delta_ils"].sum())
    for t in extra:
        if t.action in ("BUY", "SELL"):
            qty[t.asset_ticker] = qty.get(t.asset_ticker, 0.0) + (t.quantity if t.action == "BUY" else -t.quantity)
        cash += t.cash_delta_ils
    return {t: q for t, q in qty.items() if abs(q) > 1e-9}, cash


def _last_trade(rows: pd.DataFrame, extra: list[Txn], ticker: str) -> tuple[float, str] | None:
    """Price and currency of the ticker's last BUY/SELL among `rows` and then `extra`."""
    for t in reversed(extra):
        if t.asset_ticker == ticker and t.action in ("BUY", "SELL"):
            return t.price_native, t.currency
    trades = rows[(rows["asset_ticker"] == ticker) & (rows["position_delta"] != 0)]
    if len(trades):
        return float(trades["price_native"].iloc[-1]), str(trades["currency"].iloc[-1])
    return None


def _price_at(conn: sqlite3.Connection, rows: pd.DataFrame, extra: list[Txn], ticker: str,
              at: pd.Timestamp) -> tuple[float, str]:
    """A ticker's price on a day: the cached close of that day (or the last before it), else its last trade."""
    trade = _last_trade(rows, extra, ticker)
    currency = trade[1] if trade else "USD"
    closes = load_prices(conn, [ticker], end=at.normalize())[ticker].dropna()
    if len(closes):
        return float(closes.iloc[-1]), currency
    if trade is None:
        raise RuntimeError(f"no price for {ticker} on {at.date()}")
    return trade


def _reclose(conn: sqlite3.Connection, portfolio_id: str, anchor: pd.Timestamp, removed: pd.DataFrame,
             kept: pd.DataFrame, new_rows: list[Txn], target_qty: dict[str, float],
             target_cash: float) -> list[Txn]:
    """New closing rows at `anchor` that bring `kept` + `new_rows` to the recorded target.

    `removed` = the closing rows the anchor had: their price, currency and fx are reused,
    and a BUY whose removed row carried a statement cost gets that cost pro rata.
    """
    held, cash = _state(kept, new_rows)
    fx = float(removed["fx_rate_usd_ils"].iloc[0])
    trades = removed[removed["position_delta"] != 0]
    out: list[Txn] = []
    for ticker in sorted(set(held) | set(target_qty)):
        delta = target_qty.get(ticker, 0.0) - held.get(ticker, 0.0)
        if abs(delta) < 1e-9:
            continue
        own = trades[trades["asset_ticker"] == ticker]
        if len(own):
            price, currency = float(own["price_native"].iloc[-1]), str(own["currency"].iloc[-1])
            row_fx = float(own["fx_rate_usd_ils"].iloc[-1])
        else:
            price, currency = _price_at(conn, kept, new_rows, ticker, anchor)
            row_fx = fx
        basis = None
        if delta > 0:
            based = own[(own["action"] == "BUY") & own["basis_ils"].notna()]
            bought = float(based["quantity"].sum())
            if bought > 0:
                basis = round(float(based["basis_ils"].sum()) * delta / bought, 2)
        action = "BUY" if delta > 0 else "SELL"
        out.append(Txn(_iso(anchor), portfolio_id, "REAL", ticker, action, abs(delta), price, currency, row_fx,
                       basis_ils=basis))
    cash += sum(t.cash_delta_ils for t in out)
    gap = round(target_cash - cash, 2)
    if abs(gap) >= 0.01:
        out.append(cash_txn(_iso(anchor), portfolio_id, "REAL", "DEPOSIT" if gap > 0 else "WITHDRAWAL",
                            abs(gap), "ILS", fx))
    return out


def _verify(conn: sqlite3.Connection, portfolio_id: str, st: Statement, when: pd.Timestamp, fx: float,
            anchor: pd.Timestamp | None, target_qty: dict[str, float], target_cash: float) -> None:
    """Both invariants, read back from the written ledger: raises RuntimeError when either fails."""
    ledger = load_ledger(conn, portfolio_id)
    prices = {h.ticker: h.price * (fx if h.currency == "USD" else 1.0) for h in st.holdings}
    wanted = {h.ticker: h.quantity for h in st.holdings}
    positions, cash = _state(ledger[ledger["timestamp"] <= when])
    stray = sorted(t for t in positions if t not in prices)
    off = sorted(t for t, q in wanted.items() if abs(positions.get(t, 0.0) - q) > QUANTITY_TOLERANCE)
    worth = cash + sum(q * prices[t] for t, q in positions.items() if t in prices)
    if stray or off or abs(worth - st.total_ils) > INVARIANT_TOLERANCE:
        raise RuntimeError(f"statement does not reconcile: {worth:.2f} vs {st.total_ils:.2f} {stray + off}")
    if anchor is None:
        return
    positions, cash = _state(ledger[ledger["timestamp"] <= anchor])
    off = sorted(t for t in set(positions) | set(target_qty)
                 if abs(positions.get(t, 0.0) - target_qty.get(t, 0.0)) > QUANTITY_TOLERANCE)
    if off or abs(cash - target_cash) > INVARIANT_TOLERANCE:
        raise RuntimeError(f"the statement of {anchor.date()} no longer closes: cash {cash:.2f} vs "
                           f"{target_cash:.2f} {off}")


def import_statement(conn: sqlite3.Connection, st: Statement, portfolio_id: str = "ibi-spark",
                     name: str = "תיק IBI") -> dict:
    """Settle the statement on its date (see the module docstring). All-or-nothing.

    Raises NoLaterStatement when rows follow the date but no later statement day does,
    RuntimeError when the books do not close (nothing is written either way).
    """
    ledger = load_ledger(conn, portfolio_id)
    if len(ledger) and ledger["portfolio_type"].iloc[0] != "REAL":
        raise ValueError(f"{portfolio_id!r} is not a self-directed portfolio")
    when = _at_noon(st.date)
    fx = st.fx
    if fx is None:
        cached = load_fx(conn, end=st.date)
        if cached.empty:
            raise ValueError("the statement has no USD rate and none is cached")
        fx = float(cached.iloc[-1])

    def conv(currency: str) -> float:
        return fx if currency == "USD" else 1.0

    statement_qty = {h.ticker: h.quantity for h in st.holdings}
    statement_price = {h.ticker: (h.price, h.currency) for h in st.holdings}
    holdings_value = sum(h.quantity * h.price * conv(h.currency) for h in st.holdings)

    # Where the statement falls, once its own day's closing rows are set aside.
    replaced = ledger[_is_closing(ledger) & (ledger["timestamp"] == when)]
    rest = ledger.drop(replaced.index)
    before = rest[rest["timestamp"] <= when]
    after = rest[rest["timestamp"] > when]
    anchor = None
    if len(after):
        later = after[_is_closing(after)]
        if later.empty:
            raise NoLaterStatement(st.date)
        anchor = later["timestamp"].min()
    placement = ("opening" if rest.empty else "start" if before.empty
                 else "latest" if after.empty else "between")

    rows: list[Txn] = []
    estimated: list[dict] = []
    dividends = fees = 0
    if placement in ("opening", "start"):
        rows.append(cash_txn(_iso(when), portfolio_id, "REAL", "DEPOSIT", st.total_ils, "ILS", fx))
        for h in st.holdings:
            rows.append(Txn(_iso(when), portfolio_id, "REAL", h.ticker, "BUY", h.quantity, h.price, h.currency,
                            fx, 0.0, 0.0, basis_ils=h.cost_ils))
    else:
        # A movement belongs after the previous statement day: adding one before it would move that day.
        first = before["timestamp"].min()
        closed = before[_is_closing(before)]
        if len(closed):
            first = max(first, closed["timestamp"].max())
        known = set(zip(rest["timestamp"], rest["asset_ticker"], rest["action"], strict=True))
        for d in sorted(st.dividends, key=lambda d: (d.date, d.ticker)):
            at = _at_noon(d.date)
            if not first < at <= when or (at, d.ticker, "DIVIDEND") in known:
                continue
            rows.append(Txn(_iso(at), portfolio_id, "REAL", d.ticker, "DIVIDEND", 1.0, d.gross_usd, "USD", d.fx,
                            0.0, round(d.tax_usd * d.fx, 2)))
            dividends += 1
        for f in sorted(st.fees, key=lambda f: f.date):
            at = _at_noon(f.date)
            if not first < at <= when or f.amount_ils <= 0 or (at, ACCOUNT_FEE, "FEE") in known:
                continue
            rows.append(cash_txn(_iso(at), portfolio_id, "REAL", "FEE", f.amount_ils, "ILS", fx, ticker=ACCOUNT_FEE))
            fees += 1

        held, _cash = _state(before)
        for ticker in sorted(set(held) | set(statement_qty)):
            delta = statement_qty.get(ticker, 0.0) - held.get(ticker, 0.0)
            if abs(delta) < 1e-9:
                continue
            if ticker in statement_price:
                price, currency = statement_price[ticker]
            else:  # it left the statement: sold at the last price we know
                price, currency = _price_at(conn, before, [], ticker, when)
            action = "BUY" if delta > 0 else "SELL"
            rows.append(Txn(_iso(when), portfolio_id, "REAL", ticker, action, abs(delta), price, currency, fx))
            estimated.append({"kind": action, "ticker": ticker, "quantity": round(abs(delta), 6)})

        _held, cash = _state(before, rows)
        gap = round((st.total_ils - holdings_value) - cash, 2)
        if abs(gap) >= 0.01:
            action = "DEPOSIT" if gap > 0 else "WITHDRAWAL"
            rows.append(cash_txn(_iso(when), portfolio_id, "REAL", action, abs(gap), "ILS", fx))
            estimated.append({"kind": action, "amount_ils": abs(gap)})

    # The next statement day keeps its positions and cash: its closing rows are rewritten around ours.
    reclose: list[Txn] = []
    removed = ledger.iloc[0:0]
    target_qty: dict[str, float] = {}
    target_cash = 0.0
    if anchor is not None:
        target_qty, target_cash = _state(ledger[ledger["timestamp"] <= anchor])
        removed = rest[_is_closing(rest) & (rest["timestamp"] == anchor)]
        kept = rest[rest["timestamp"] <= anchor].drop(removed.index)
        reclose = _reclose(conn, portfolio_id, anchor, removed, kept, rows, target_qty, target_cash)

    try:
        ensure_portfolio(conn, portfolio_id, name, "REAL")
        drop = [int(i) for i in replaced["id"]] + [int(i) for i in removed["id"]]
        if drop:
            conn.execute(f"DELETE FROM wealth_transactions WHERE id IN ({','.join('?' * len(drop))})", drop)
        inserted = insert_txns(conn, rows + reclose)
        day = st.date.normalize()
        for h in st.holdings:
            store_prices(conn, h.ticker, pd.Series([h.price], index=[day]))
        store_prices(conn, FX_TICKER, pd.Series([fx], index=[day]))
        # The statement is the truth: the books must close on its total (and the next day on its own).
        _verify(conn, portfolio_id, st, when, fx, anchor, target_qty, target_cash)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {
        "statement_date": st.date.strftime("%Y-%m-%d"),
        "placement": placement,
        "refreshed": not replaced.empty,
        "opening": placement in ("opening", "start"),
        "total_ils": st.total_ils,
        "holdings": len(st.holdings),
        "inserted": inserted,
        "dividends": dividends,
        "fees": fees,
        "estimated": estimated,
        "reclosed": anchor.strftime("%Y-%m-%d") if anchor is not None else None,
        "unparsed": list(st.unparsed),
    }
