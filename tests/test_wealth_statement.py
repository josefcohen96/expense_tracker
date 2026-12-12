"""נטו: IBI's monthly PDF statement → the IBI portfolio (services/wealth/statement.py).

Fixtures are invented numbers in the statement's shape. pypdf hands Hebrew back in
visual (reversed) order, so every fixture exists in both directions.
"""
from __future__ import annotations

import itertools
import sqlite3
from datetime import date

import pandas as pd
import pytest
from wealth_seed import wipe

from app.backend.app.db import wealth as wealth_schema
from app.backend.app.services.wealth import statement
from app.backend.app.services.wealth.analytics import holdings, portfolio_valuation
from app.backend.app.services.wealth.ledger import COLUMNS, Txn, ensure_portfolio, insert_txns, load_ledger

FIRST = date(2026, 9, 30)
SECOND = date(2026, 10, 30)
THIRD = date(2026, 11, 30)


# -- fixtures -------------------------------------------------------------------

def heb(text: str, visual: bool) -> str:
    """Hebrew as pypdf returns it (visual: reversed) or as written."""
    return text[::-1] if visual else text


def _date_line(day: date, visual: bool) -> str:
    logical = f"הננו מתכבדים להציג את מצב חשבונך אצלנו ליום: {day:%d/%m/%Y}"
    return " " + logical[::-1] if visual else logical


def _move(value_day, balance, commission, amount, rate, qty, kind, name, paper, executed, visual):
    return (f"{value_day} {balance} {commission} {amount} {rate} {qty} {heb(kind, visual)} {name} "
            f"{paper} {executed}")


def first_statement(visual: bool = True) -> list[str]:
    return [
        _date_line(FIRST, visual),
        heb("פירוט יתרות", visual),
        "מספר ניירשם ניירכמותשער נוכחיעלות רכישהשווי נייר בשקלים ",
        "27.56 2,190.00 2,000.00 6000.00 10.00  COCA-COLA (KO) 11110001",
        "28.70 2,281.25 1,800.00 25000.00 2.50  TAIWAN SEMI(TSM 11110002",
        "27.56 2,190.00 2,500.00 20000.00 3.00  ZS US 21110003",
        f"12.58 1,000.00 900.00 5000.00 20.00  {heb('טבע', visual)} 62900004",
        f"0.05 3.65 20000.00  {heb('דיבידנד/ריבית', visual)} ZS US 21110003",
        f"1.26 100.00 {heb('יתרה כספית', visual)}",
        f"0.00 0.00 0.00 0.00 12.50  {heb('מגן מס', visual)}62 09990002",
        f"2.30 182.50 0.00 365.00 50.00 {heb('דולר ארה״ב', visual)} 00099028",
        f"100.00 7,947.40 {heb('סה\"כ', visual)}",
        "1.",
        _move("16/09/26", "52.00", "0.00", "0.00", "364.00", "2.00", "הפ/דיב", "KO US", "99028", "15/09/26", visual),
        _move("16/09/26", "51.50", "0.00", "0.00", "364.00", "-0.50", "מש/מסח", "KO US", "99028", "15/09/26", visual),
    ]


def second_statement(visual: bool = True) -> list[str]:
    return [
        _date_line(SECOND, visual),
        "29.87 2,523.40 2,210.00 6200.00 11.00  COCA-COLA (KO) 11110001",
        "28.47 2,405.00 1,800.00 26000.00 2.50  TAIWAN SEMI(TSM 11110002",
        f"12.07 1,020.00 900.00 5100.00 20.00  {heb('טבע', visual)} 62900004",
        f"25.21 2,130.00 {heb('יתרה כספית', visual)}",
        f"0.00 0.00 0.00 0.00 3.10  {heb('מגן מס', visual)}62 09990002",
        f"4.38 370.00 0.00 370.00 100.00 {heb('דולר ארה״ב', visual)} 00099028",
        f"100.00 8,448.40 {heb('סה\"כ', visual)}",
        _move("16/10/26 ", "60.00", "0.00", "0.00", "368.00", "5.00", "הפ/דיב", "KO US", "99028", "15/10/26", visual),
        _move("16/10/26", "58.75", "0.00", "0.00", "368.00", "-1.25", "מש/מסח", "KO US", "99028", "15/10/26", visual),
        _move("16/10/26", "58.25", "0.00", "0.00", "368.00", "-0.50", "מש/מס", "KO US", "99028", "15/10/26", visual),
        _move("16/10/26", "1.00", "0.00", "0.00", "100.00", "1.00", "הפקדה מס תקבולים", "62", "9990001", "15/10/26", visual),
        _move("02/11/26", "0.00", "0.00", "-15.00", "0.00", "0.00", "ד.טפול", "דמי שימוש/ניהול", "900", "30/10/26", visual),
        _move("20/10/26", "500.00", "5.00", "-229.40", "6200.00", "1.00", "קניה", "KO US", "11110001", "19/10/26", visual),
    ]


def third_statement(visual: bool = True) -> list[str]:
    """A month later: TSM left, NVDA came in, a dividend and the account fee."""
    return [
        _date_line(THIRD, visual),
        "32.27 2,640.00 2,439.40 6400.00 11.00  COCA-COLA (KO) 11110001",
        "13.75 1,125.00 1,100.00 15000.00 2.00  NVIDIA (NVDA) 11110005",
        f"12.71 1,040.00 900.00 5200.00 20.00  {heb('טבע', visual)} 62900004",
        f"36.67 3,000.00 {heb('יתרה כספית', visual)}",
        f"4.58 375.00 0.00 375.00 100.00 {heb('דולר ארה״ב', visual)} 00099028",
        f"100.00 8,180.00 {heb('סה\"כ', visual)}",
        _move("16/11/26", "70.00", "0.00", "0.00", "375.00", "6.00", "הפ/דיב", "KO US", "99028", "15/11/26", visual),
        _move("16/11/26", "68.50", "0.00", "0.00", "375.00", "-1.50", "מש/מסח", "KO US", "99028", "15/11/26", visual),
        _move("02/12/26", "0.00", "0.00", "-15.00", "0.00", "0.00", "ד.טפול", "דמי שימוש/ניהול", "900", "30/11/26", visual),
    ]


def memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    wealth_schema.ensure_schema(conn)
    return conn


@pytest.fixture
def conn():
    connection = memory_db()
    yield connection
    connection.close()


STATEMENTS = {"A": first_statement, "B": second_statement, "C": third_statement}


def books(conn) -> list[tuple]:
    """Every ledger row without its id, floats rounded, in a fixed order: two ledgers compare equal."""
    def cell(value):
        return repr(round(value, 6) + 0.0) if isinstance(value, float) else repr(value)

    rows = conn.execute(f"SELECT {','.join(COLUMNS)} FROM wealth_transactions").fetchall()
    return sorted(tuple(cell(v) for v in row) for row in rows)


def state_after(conn, day: date) -> tuple[dict[str, float], float]:
    """Quantity per ticker and cash after every row up to the statement time of `day`."""
    ledger = load_ledger(conn, "ibi-spark")
    upto = ledger[ledger["timestamp"] <= pd.Timestamp(day) + pd.Timedelta(hours=12)]
    qty = upto.groupby("asset_ticker")["position_delta"].sum()
    return ({t: round(float(q), 6) for t, q in qty.items() if abs(q) > 1e-9},
            float(upto["cash_delta_ils"].sum()))


def load(conn, *names: str) -> list[dict]:
    return [statement.import_statement(conn, statement.parse_statement(STATEMENTS[n]())) for n in names]


def minimal_pdf(lines: list[str]) -> bytes:
    """A valid one-page PDF: one Helvetica text stream, one line per entry (Latin only)."""
    def escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 12 Tf", "72 720 Td", "14 TL"]
    for i, line in enumerate(lines):
        ops.append(("" if i == 0 else "T* ") + f"({escape(line)}) Tj")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# -- criterion 1 + 4: parsing ------------------------------------------------------

@pytest.mark.parametrize("visual", [True, False], ids=["reversed-hebrew", "logical-hebrew"])
def test_parse_statement(visual):
    st = statement.parse_statement(first_statement(visual))
    assert st.date == pd.Timestamp(FIRST)
    assert st.fx == pytest.approx(3.65)
    assert st.total_ils == pytest.approx(7947.40)
    got = {h.ticker: h for h in st.holdings}
    assert set(got) == {"KO", "TSM", "ZS", "IL-62900004"}  # no tax paper, USD cash or receivable
    ko, tsm, il = got["KO"], got["TSM"], got["IL-62900004"]
    assert (ko.quantity, ko.price, ko.currency, ko.cost_ils, ko.value_ils) == (10, 60.0, "USD", 2000.0, 2190.0)
    assert (tsm.quantity, tsm.price, tsm.currency) == (2.5, 250.0, "USD")
    assert (il.quantity, il.price, il.currency, il.cost_ils) == (20, 50.0, "ILS", 900.0)
    assert st.cash_ils == pytest.approx(7947.40 - (2190 + 2281.25 + 2190 + 1000))
    assert [(d.ticker, d.gross_usd, d.tax_usd) for d in st.dividends] == [("KO", 2.0, 0.5)]
    assert st.unparsed == []


@pytest.mark.parametrize("visual", [True, False], ids=["reversed-hebrew", "logical-hebrew"])
def test_parse_movements(visual):
    st = statement.parse_statement(second_statement(visual))
    assert st.fx == pytest.approx(3.70)
    (div,) = st.dividends
    assert (div.date, div.ticker, div.gross_usd, div.tax_usd, div.fx) == (
        pd.Timestamp(2026, 10, 15), "KO", 5.0, pytest.approx(1.75), pytest.approx(3.68))
    assert [(f.date, f.amount_ils) for f in st.fees] == [(pd.Timestamp(2026, 10, 30), 15.0)]
    assert len(st.unparsed) == 1 and "11110001" in st.unparsed[0]  # a trade line: left to the snapshot diff


def test_ticker_rules():
    assert statement.ticker_of("COCA-COLA (KO)", "1") == "KO"
    assert statement.ticker_of("TAIWAN SEMI(TSM", "1") == "TSM"
    assert statement.ticker_of("ZS US", "1") == "ZS"
    assert statement.ticker_of("טבע", "62900004") == "IL-62900004"


def test_rate_from_a_dollar_holding_when_there_is_no_usd_cash_line():
    # the dollars sit in the shekel balance instead, so the table still makes up the total
    lines = [line.replace("1.26 100.00", "3.56 282.50") for line in first_statement() if "00099028" not in line]
    assert statement.parse_statement(lines).fx == pytest.approx(3.65)


def test_not_a_statement():
    with pytest.raises(statement.StatementError):
        statement.parse_statement(["hello", "12.00 3.00 world"])


# -- criterion 2: the opening statement ------------------------------------------------

def test_opening_import(conn):
    result = statement.import_statement(conn, statement.parse_statement(first_statement()))
    assert result["opening"] is True and result["holdings"] == 4
    assert result["dividends"] == 0 and result["estimated"] == []
    ledger = load_ledger(conn, "ibi-spark")
    assert sorted(ledger["action"]) == ["BUY"] * 4 + ["DEPOSIT"]  # no dividend rows from the opening month
    assert (ledger["commission_ils"] == 0).all()

    v = portfolio_valuation(conn, "ibi-spark")
    assert v.daily.at[pd.Timestamp(FIRST), "value_ils"] == pytest.approx(7947.40, abs=0.05)

    held = {h["ticker"]: h for h in holdings(conn, "ibi-spark")["holdings"]}
    assert held["KO"]["cost_ils"] == pytest.approx(2000.0)
    assert held["ZS"]["cost_ils"] == pytest.approx(2500.0)
    assert held["KO"]["est_tax_ils"] == pytest.approx(0.25 * (2190 - 2000))  # tax on the statement's cost
    assert held["ZS"]["est_tax_ils"] == 0.0  # a loss on that cost
    # the unrealized liability of the valuation uses the same cost: KO +190, TSM +481.25, IL +100, ZS -310
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.25 * (190 + 481.25 + 100 - 310))

    prices = conn.execute("SELECT ticker, close FROM wealth_prices WHERE date = '2026-09-30'").fetchall()
    assert dict((r["ticker"], r["close"]) for r in prices) == {
        "KO": 60.0, "TSM": 250.0, "ZS": 200.0, "IL-62900004": 50.0, "USDILS=X": 3.65}


# -- criterion 3: a later statement -------------------------------------------------------

def test_later_statement_reconciles_to_the_total(conn):
    statement.import_statement(conn, statement.parse_statement(first_statement()))
    result = statement.import_statement(conn, statement.parse_statement(second_statement()))
    assert result["opening"] is False
    assert (result["dividends"], result["fees"]) == (1, 1)
    assert result["estimated"] == [
        {"kind": "BUY", "ticker": "KO", "quantity": 1.0},
        {"kind": "SELL", "ticker": "ZS", "quantity": 3.0},
        {"kind": "DEPOSIT", "amount_ils": pytest.approx(226.29)},
    ]
    assert len(result["unparsed"]) == 1

    rows = load_ledger(conn, "ibi-spark")
    new = rows[rows["timestamp"] > pd.Timestamp(2026, 9, 30, 12)]
    div = new[new["action"] == "DIVIDEND"].iloc[0]
    assert (div["timestamp"], div["asset_ticker"], div["price_native"], div["fx_rate_usd_ils"]) == (
        pd.Timestamp(2026, 10, 15, 12), "KO", 5.0, 3.68)
    assert div["tax_withheld_ils"] == pytest.approx(1.75 * 3.68, abs=0.01)
    fee = new[new["action"] == "FEE"].iloc[0]
    assert (fee["asset_ticker"], fee["notional_ils"]) == ("ACCOUNT_FEE", 15.0)
    sell = new[new["action"] == "SELL"].iloc[0]
    assert (sell["asset_ticker"], sell["price_native"], sell["tax_withheld_ils"]) == ("ZS", 200.0, 0.0)

    v = portfolio_valuation(conn, "ibi-spark")
    assert v.daily.at[pd.Timestamp(SECOND), "value_ils"] == pytest.approx(8448.40, abs=0.05)
    held = holdings(conn, "ibi-spark")
    assert held["fees_by_kind_ils"]["ACCOUNT_FEE"] == pytest.approx(15.0)
    assert held["fees_by_kind_ils"]["TAX_WITHHELD"] == pytest.approx(6.44, abs=0.01)
    assert {h["ticker"] for h in held["holdings"]} == {"KO", "TSM", "IL-62900004"}
    ko = next(h for h in held["holdings"] if h["ticker"] == "KO")
    assert ko["quantity"] == 11 and ko["cost_ils"] == pytest.approx(2000.0 + 62 * 3.70)


# -- criterion 4: the same statement twice, not a statement ------------------------------------

def test_the_same_statement_twice_changes_nothing(conn):
    st = statement.parse_statement(first_statement())
    statement.import_statement(conn, st)
    before = books(conn)
    again = statement.import_statement(conn, st)
    assert again["refreshed"] is True and again["placement"] == "opening" and again["reclosed"] is None
    assert books(conn) == before


def test_a_statement_that_does_not_add_up_writes_nothing(conn):
    statement.import_statement(conn, statement.parse_statement(first_statement()))
    later = statement.parse_statement(second_statement())
    broken = statement.Statement(later.date, later.fx, later.total_ils, later.holdings[:1] * 2,
                                 later.dividends, later.fees, later.unparsed)  # KO twice: cannot reconcile
    with pytest.raises(RuntimeError):
        statement.import_statement(conn, broken)
    assert conn.execute("SELECT COUNT(*) FROM wealth_transactions").fetchone()[0] == 5


# -- statements in any order (השלמת עבר) ------------------------------------------------------

def _file_trades_in_october(connection) -> None:
    """What an IBI CSV import leaves: trades at their own hour, no statement day."""
    ensure_portfolio(connection, "ibi-spark", "תיק IBI", "REAL")
    insert_txns(connection, [
        Txn("2026-10-05T10:00:00", "ibi-spark", "REAL", "CASH", "DEPOSIT", 1000.0, 1.0, "ILS", 3.7),
        Txn("2026-10-05T10:30:00", "ibi-spark", "REAL", "KO", "BUY", 2.0, 62.0, "USD", 3.7),
    ])


def test_third_statement_parses():
    st = statement.parse_statement(third_statement())
    assert st.date == pd.Timestamp(THIRD) and st.fx == pytest.approx(3.75)
    assert {h.ticker: h.quantity for h in st.holdings} == {"KO": 11, "NVDA": 2, "IL-62900004": 20}
    assert [(d.ticker, d.gross_usd, d.tax_usd) for d in st.dividends] == [("KO", 6.0, 1.5)]
    assert [f.amount_ils for f in st.fees] == [15.0]


def test_an_older_statement_becomes_the_opening(conn):
    load(conn, "B")
    after_b = state_after(conn, SECOND)
    (result,) = load(conn, "A")
    assert (result["placement"], result["opening"], result["refreshed"], result["reclosed"]) == (
        "start", True, False, "2026-10-30")
    assert result["estimated"] == [] and result["dividends"] == 0

    ledger = load_ledger(conn, "ibi-spark")
    assert ledger["timestamp"].min() == pd.Timestamp(2026, 9, 30, 12)
    qty, cash = state_after(conn, SECOND)
    assert qty == after_b[0] and cash == pytest.approx(after_b[1], abs=0.01)
    v = portfolio_valuation(conn, "ibi-spark")
    assert v.daily.at[pd.Timestamp(FIRST), "value_ils"] == pytest.approx(7947.40, abs=0.05)
    assert v.daily.at[pd.Timestamp(SECOND), "value_ils"] == pytest.approx(8448.40, abs=0.05)


def test_a_statement_between_two_others_keeps_the_later_day(conn):
    load(conn, "A", "C")
    after_c = state_after(conn, THIRD)
    (result,) = load(conn, "B")
    assert (result["placement"], result["opening"], result["reclosed"]) == ("between", False, "2026-11-30")
    assert (result["dividends"], result["fees"]) == (1, 1)
    assert [e["kind"] for e in result["estimated"]] == ["BUY", "SELL", "DEPOSIT"]

    at_b, cash_b = state_after(conn, SECOND)
    assert at_b == {"KO": 11, "TSM": 2.5, "IL-62900004": 20}
    st = statement.parse_statement(second_statement())
    value = sum(h.quantity * h.price * (st.fx if h.currency == "USD" else 1.0) for h in st.holdings)
    assert cash_b + value == pytest.approx(8448.40, abs=0.05)
    qty, cash = state_after(conn, THIRD)
    assert qty == after_c[0] and cash == pytest.approx(after_c[1], abs=0.01)
    rows = load_ledger(conn, "ibi-spark")
    assert len(rows[(rows["action"] == "DIVIDEND") & (rows["timestamp"] == pd.Timestamp(2026, 10, 15, 12))]) == 1


@pytest.mark.parametrize("order", list(itertools.permutations("ABC")), ids="".join)
def test_any_order_then_one_batch_gives_the_same_books(order):
    reference = memory_db()
    load(reference, "A", "B", "C")
    expected = books(reference)
    reference.close()

    connection = memory_db()
    try:
        load(connection, *order)
        results = load(connection, "A", "B", "C")  # one batch: the route imports oldest first
        assert all(r["refreshed"] for r in results)
        assert books(connection) == expected
    finally:
        connection.close()


def test_reupload_recovers_dividends_the_opening_dropped(conn):
    load(conn, "B", "A")
    rows = load_ledger(conn, "ibi-spark")
    assert not (rows["action"] == "DIVIDEND").any()  # B was the opening: its movements were ignored
    (result,) = load(conn, "B")
    assert (result["placement"], result["refreshed"], result["dividends"], result["fees"]) == ("latest", True, 1, 1)
    rows = load_ledger(conn, "ibi-spark")
    div = rows[rows["action"] == "DIVIDEND"]
    assert list(div["timestamp"]) == [pd.Timestamp(2026, 10, 15, 12)] and list(div["asset_ticker"]) == ["KO"]


def test_reclose_keeps_statement_basis_proportionally(conn):
    load(conn, "B", "A")  # B opened with KO 11 at a cost of 2,210; A holds 10 of them
    rows = load_ledger(conn, "ibi-spark")
    buy = rows[(rows["timestamp"] == pd.Timestamp(2026, 10, 30, 12)) & (rows["action"] == "BUY")]
    ko = buy[buy["asset_ticker"] == "KO"].iloc[0]
    assert ko["quantity"] == pytest.approx(1.0)
    assert ko["basis_ils"] == pytest.approx(round(2210.0 * 1 / 11, 2))
    assert ko["price_native"] == pytest.approx(62.0) and ko["fx_rate_usd_ils"] == pytest.approx(3.70)
    sell = rows[(rows["timestamp"] == pd.Timestamp(2026, 10, 30, 12)) & (rows["action"] == "SELL")]
    assert list(sell["asset_ticker"]) == ["ZS"] and sell["basis_ils"].isna().all()


def test_no_later_statement_day_is_refused(conn):
    _file_trades_in_october(conn)
    conn.commit()
    before = books(conn)
    with pytest.raises(statement.NoLaterStatement):
        load(conn, "A")
    assert books(conn) == before
    assert conn.execute("SELECT COUNT(*) FROM wealth_prices").fetchone()[0] == 0


def test_a_reclose_that_misses_the_target_writes_nothing(conn, monkeypatch):
    load(conn, "B")
    before = books(conn)
    real = statement._reclose
    monkeypatch.setattr(statement, "_reclose", lambda *args: real(*args)[:-1])  # drop one closing row
    with pytest.raises(RuntimeError):
        load(conn, "A")
    assert books(conn) == before
    assert conn.execute("SELECT COUNT(*) FROM wealth_prices WHERE date = '2026-09-30'").fetchone()[0] == 0


# -- criterion 5: a real PDF ---------------------------------------------------------------

def test_extract_lines_reads_a_pdf():
    lines = ["IBI statement test", "12.50 3,000.00 4000.00 2.00  ZS US 21110003", "100.00 3,000.00 TOTAL"]
    assert [line.strip() for line in statement.extract_lines(minimal_pdf(lines))] == lines


def test_extract_lines_refuses_garbage():
    with pytest.raises(ValueError):
        statement.extract_lines(b"not a pdf at all")


# -- criterion 6: the basis_ils migration ------------------------------------------------------

def test_old_databases_get_basis_ils():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE wealth_portfolios (id TEXT PRIMARY KEY, name TEXT NOT NULL,
            portfolio_type TEXT NOT NULL, description TEXT NOT NULL DEFAULT '');
        CREATE TABLE wealth_transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
            portfolio_id TEXT NOT NULL, portfolio_type TEXT NOT NULL, asset_ticker TEXT NOT NULL,
            action TEXT NOT NULL, quantity REAL NOT NULL, price_native REAL NOT NULL, currency TEXT NOT NULL,
            fx_rate_usd_ils REAL NOT NULL, commission_ils REAL NOT NULL DEFAULT 0,
            tax_withheld_ils REAL NOT NULL DEFAULT 0);
        INSERT INTO wealth_portfolios VALUES ('p', 'P', 'REAL', '');
        INSERT INTO wealth_transactions (timestamp, portfolio_id, portfolio_type, asset_ticker, action, quantity,
            price_native, currency, fx_rate_usd_ils, commission_ils)
        VALUES ('2026-01-05T10:00:00', 'p', 'REAL', 'CASH', 'DEPOSIT', 1000, 1, 'ILS', 3.6, 0),
               ('2026-01-05T11:00:00', 'p', 'REAL', 'AAA', 'BUY', 10, 90, 'ILS', 3.6, 3);
        CREATE TABLE wealth_prices (ticker TEXT, date TEXT, close REAL, PRIMARY KEY (ticker, date));
        INSERT INTO wealth_prices VALUES ('AAA', '2026-01-05', 100), ('USDILS=X', '2026-01-05', 3.6);
    """)
    wealth_schema.ensure_schema(conn)
    wealth_schema.ensure_schema(conn)  # idempotent
    cols = [r[1] for r in conn.execute("PRAGMA table_info('wealth_transactions')")]
    assert "basis_ils" in cols
    assert conn.execute("SELECT COUNT(*) FROM wealth_transactions WHERE basis_ils IS NULL").fetchone()[0] == 2
    (aaa,) = holdings(conn, "p")["holdings"]
    assert aaa["cost_ils"] == pytest.approx(900 + 3)  # no basis: what was paid, as before
    conn.close()


# -- over HTTP ---------------------------------------------------------------------------------

@pytest.fixture()
def wealth_db(app_client, temp_db_path):
    connection = sqlite3.connect(str(temp_db_path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    wipe(connection)
    try:
        yield connection
    finally:
        wipe(connection)
        connection.close()


def _upload(client, content=b"%PDF-1.4 stub"):
    return client.post("/api/wealth/import/ibi-statement",
                       files={"file": ("ibi.pdf", content, "application/pdf")})


def _live_statement_module():
    """The module the route imports now (another suite may have re-imported the app's modules)."""
    import importlib

    return importlib.import_module("app.backend.app.services.wealth.statement")


def test_route_opens_then_refreshes_the_same_statement(app_client, wealth_db, monkeypatch):
    live = _live_statement_module()
    monkeypatch.setattr(live, "extract_lines", lambda _bytes: first_statement())
    r = _upload(app_client)
    assert r.status_code == 200, r.text
    (body,) = r.json()["statements"]
    assert r.json()["failed"] == []
    assert (body["filename"], body["statement_date"], body["placement"], body["opening"], body["holdings"],
            body["inserted"]) == ("ibi.pdf", "2026-09-30", "opening", True, 4, 5)
    assert body["total_ils"] == pytest.approx(7947.40)
    name = wealth_db.execute("SELECT name FROM wealth_portfolios WHERE id = 'ibi-spark'").fetchone()[0]
    assert name == "תיק IBI"

    before = books(wealth_db)
    again = _upload(app_client)
    assert again.status_code == 200, again.text
    assert again.json()["statements"][0]["refreshed"] is True
    assert books(wealth_db) == before

    monkeypatch.setattr(live, "extract_lines", lambda _bytes: second_statement())
    later = _upload(app_client)
    assert later.status_code == 200, later.text
    (body,) = later.json()["statements"]
    assert body["placement"] == "latest" and body["reclosed"] is None
    assert [e["kind"] for e in body["estimated"]] == ["BUY", "SELL", "DEPOSIT"]


def test_route_refuses_what_is_not_a_statement(app_client, wealth_db):
    other = _upload(app_client, minimal_pdf(["Some other PDF", "Nothing to see"]))
    assert other.status_code == 422 and other.json()["detail"] == "לא זיהיתי דוח חודשי של IBI בקובץ"
    broken = _upload(app_client, b"this is not a pdf")
    assert broken.status_code == 422 and broken.json()["detail"] == "לא הצלחתי לקרוא את קובץ ה-PDF"
    assert wealth_db.execute("SELECT COUNT(*) FROM wealth_transactions").fetchone()[0] == 0


# -- engine corrections --------------------------------------------------------------------

def test_refresh_survives_a_ticker_yahoo_does_not_know(conn, monkeypatch):
    import sys
    import types

    from app.backend.app.services.wealth import market

    def download(ticker, start, end, **_):
        if ticker == "IL-62900004":
            raise KeyError("unknown symbol")
        index = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1))
        return pd.DataFrame({"Close": [10.0] * len(index)}, index=index)

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    written = market.refresh(conn, ["KO", "IL-62900004"], date(2026, 10, 1), date(2026, 10, 9))
    assert written["IL-62900004"] == 0 and written["KO"] > 0 and written["USDILS=X"] > 0

    def down(*_args, **_kwargs):
        raise ConnectionError("offline")

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=down))
    with pytest.raises(ConnectionError):  # nothing at all could be fetched: the route turns this into 502
        market.refresh(conn, ["ZS"], date(2026, 10, 1), date(2026, 10, 9))


def test_conversion_spread_is_ibis_point_seven_percent():
    from app.backend.app.services.wealth.config import IBI_COSTS, SHADOW_COSTS

    assert IBI_COSTS.fx_spread_pct == SHADOW_COSTS.fx_spread_pct == 0.007


def test_route_places_an_older_statement_before_the_rest(app_client, wealth_db, monkeypatch):
    """A statement older than the portfolio is no longer refused: it becomes the opening."""
    live = _live_statement_module()
    monkeypatch.setattr(live, "extract_lines", lambda _bytes: second_statement())
    assert _upload(app_client).status_code == 200

    monkeypatch.setattr(live, "extract_lines", lambda _bytes: first_statement())
    older = _upload(app_client)
    assert older.status_code == 200, older.text
    (body,) = older.json()["statements"]
    assert (body["placement"], body["opening"], body["reclosed"]) == ("start", True, "2026-10-30")


def test_route_says_why_a_statement_cannot_be_placed(app_client, wealth_db, monkeypatch):
    _file_trades_in_october(wealth_db)
    wealth_db.commit()
    live = _live_statement_module()
    monkeypatch.setattr(live, "extract_lines", lambda _bytes: first_statement())
    r = _upload(app_client)
    assert r.status_code == 422
    assert r.json()["detail"] == ("אחרי 30/09/2026 יש בתיק רק תנועות מקובץ, בלי דוח חודשי — "
                                  "אי אפשר לשבץ דוח באמצע")
    assert wealth_db.execute("SELECT COUNT(*) FROM wealth_transactions").fetchone()[0] == 2


def _many(client, *named: tuple[str, bytes]):
    return client.post("/api/wealth/import/ibi-statement",
                       files=[("file", (filename, content, "application/pdf")) for filename, content in named])


def _by_content(monkeypatch):
    live = _live_statement_module()
    pages = {b"A": first_statement(), b"B": second_statement(), b"C": third_statement(), b"X": ["hello", "1.00 x"]}
    monkeypatch.setattr(live, "extract_lines", lambda content: pages[content])


def test_route_takes_many_files_oldest_first(app_client, wealth_db, monkeypatch, conn):
    _by_content(monkeypatch)
    r = _many(app_client, ("nov.pdf", b"C"), ("oct.pdf", b"B"), ("sep.pdf", b"A"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == []
    assert [(s["filename"], s["statement_date"], s["placement"]) for s in body["statements"]] == [
        ("sep.pdf", "2026-09-30", "opening"), ("oct.pdf", "2026-10-30", "latest"),
        ("nov.pdf", "2026-11-30", "latest")]
    load(conn, "A", "B", "C")
    assert books(wealth_db) == books(conn)


def test_route_reports_a_bad_file_and_imports_the_rest(app_client, wealth_db, monkeypatch):
    _by_content(monkeypatch)
    r = _many(app_client, ("oct.pdf", b"B"), ("notes.pdf", b"X"), ("sep.pdf", b"A"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["statement_date"] for s in body["statements"]] == ["2026-09-30", "2026-10-30"]
    assert body["failed"] == [{"filename": "notes.pdf", "detail": "לא זיהיתי דוח חודשי של IBI בקובץ"}]

    only_bad = _many(app_client, ("notes.pdf", b"X"))
    assert only_bad.status_code == 422 and only_bad.json()["detail"] == "לא זיהיתי דוח חודשי של IBI בקובץ"


# -- another statement's text in the page background ---------------------------------------------

def _foreign_block() -> list[str]:
    """What IBI's page template can carry: an old statement of another size, its Hebrew unreadable."""
    return [
        "       : 0202/60/03",
        "12.00 6,000.00 5,500.00 30000.00 20.00  11220001",
        "8.00 4,000.00 4,400.00 4000.00 100.00 ACME CORP (ACME) 11220002",
        "73.44 36,720.00 30,000.00 6000.00 100.00  COCA-COLA (KO) 11110001",
        "6.56 3,280.00  ",
        "100.00 50,000.00",
        "02/06/20 100.00 0.00 0.00 4,100.00 100.00 ACME CORP (ACME) 1220002 01/06/20",
        "09/06/20 20.00 0.00 0.00 29,500.00 20.00 /  1220001 01/06/20",
    ]


@pytest.mark.parametrize("make", [first_statement, second_statement], ids=["opening", "later"])
def test_another_statements_lines_on_every_page_are_ignored(make):
    clean = statement.parse_statement(make())
    noisy = statement.parse_statement(_foreign_block() + make()[:5] + _foreign_block() + make()[5:] + _foreign_block())
    assert noisy == clean
    assert noisy.unparsed == clean.unparsed


def test_a_table_that_does_not_make_up_the_total_is_refused():
    lines = [line.replace("7,947.40", "9,947.40") if "7,947.40" in line else line for line in first_statement()]
    with pytest.raises(statement.StatementError):
        statement.parse_statement(lines)


def test_the_tax_owed_at_opening_is_not_a_loss_of_the_first_day(conn):
    """A statement opens positions on their old cost: after-tax growth still starts from 0."""
    from app.backend.app.services.wealth.analytics import metrics

    statement.import_statement(conn, statement.parse_statement(first_statement()))
    v = portfolio_valuation(conn, "ibi-spark")
    owed = 0.25 * (190 + 481.25 + 100 - 310)
    assert v.daily["liability_in_ils"].iloc[0] == pytest.approx(owed)
    for mode in ("GROSS", "NET_FEES", "NET_TAX"):
        assert v.returns(mode).iloc[0] == pytest.approx(0.0, abs=1e-9)
    assert v.series("NET_TAX")["value"].iloc[0] == pytest.approx(7947.40 - owed, abs=0.05)
    found = metrics(v, pd.Series(0.0, index=v.daily.index), "NET_TAX", "ILS")
    assert found["tax_drag_ils"] == pytest.approx(0.0, abs=0.01)
