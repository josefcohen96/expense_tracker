"""נטו: the wealth module's JSON API (`/api/wealth`, Yosef only — see services/access.py).

The engine (services/wealth/) pulls in pandas and numpy, so it is imported inside
the handlers: the app starts without loading either.

The three `/shadow/*` POST routes are @public so a strategy script on Yosef's
machine can send paper orders with `Authorization: Bearer <WEALTH_API_TOKEN>`;
without a valid token they still require Yosef's own session.
"""
from __future__ import annotations

import datetime as dt
import hmac
import json
import os
import re
import sqlite3

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field

from ..auth import public
from ..db import get_db_conn
from ..services.access import can_access_wealth
from ..services.auth_middleware import request_user
from ..services.wealth.config import CURRENCIES, TRUTH_MODES  # plain constants, no pandas

router = APIRouter(prefix="/api/wealth", tags=["wealth"])

IBI_PORTFOLIO_NAME = "תיק IBI"
PROVIDENT_PORTFOLIO_NAME = "גמל הראל"

_NOTHING_IMPORTED = "שום דבר לא יובא. יש לתקן את השורות ולנסות שוב."
_NOT_LOGGED_IN = "נדרשת התחברות"
_FORBIDDEN = "אין לך הרשאה לפעולה הזו"
_BAD_TOKEN = "אסימון לא תקין"
_NOT_A_STATEMENT = "לא זיהיתי דוח חודשי של IBI בקובץ"
_UNREADABLE_PDF = "לא הצלחתי לקרוא את קובץ ה-PDF"
_NO_FX_FOR_FILE = "לא הצלחתי להביא שער דולר לתאריכי הקובץ. נסו שוב מאוחר יותר."


# -- shared plumbing ------------------------------------------------------------

def view(mode: str = Query("NET_FEES"), currency: str = Query("ILS"),
         start: dt.date | None = None, end: dt.date | None = None) -> dict:
    if mode not in TRUTH_MODES:
        raise HTTPException(422, f"מצב אמת לא מוכר: {mode}")
    if currency not in CURRENCIES:
        raise HTTPException(422, f"מטבע לא מוכר: {currency}")
    return {"mode": mode, "currency": currency,
            "start": start.isoformat() if start else None, "end": end.isoformat() if end else None}


def _guard(call, *args, **kwargs):
    """Domain errors (bad order, missing price, unknown portfolio) become a 400 with the reason."""
    try:
        return call(*args, **kwargs)
    except (ValueError, LookupError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _strategy_caller(request: Request) -> None:
    """Gate of the @public shadow routes: a valid WEALTH_API_TOKEN bearer, or Yosef's session.

    A bearer token sent while WEALTH_API_TOKEN is set must match (401 otherwise).
    With the variable unset the token path is off and only a session counts.
    """
    expected = (os.environ.get("WEALTH_API_TOKEN") or "").strip()
    scheme, _, supplied = (request.headers.get("authorization") or "").partition(" ")
    if expected and scheme.lower() == "bearer":
        if hmac.compare_digest(supplied.strip().encode("utf-8"), expected.encode("utf-8")):
            return
        raise HTTPException(401, _BAD_TOKEN)
    user = request_user(request)
    if not user:
        raise HTTPException(401, _NOT_LOGGED_IN)
    if not can_access_wealth(user):
        raise HTTPException(403, _FORBIDDEN)


def _portfolio_exists(conn: sqlite3.Connection, portfolio_id: str) -> bool:
    return conn.execute("SELECT 1 FROM wealth_portfolios WHERE id = ?", (portfolio_id,)).fetchone() is not None


# -- read ---------------------------------------------------------------------

@router.get("/portfolios")
def api_wealth_portfolios(conn: sqlite3.Connection = Depends(get_db_conn)) -> list[dict]:
    from ..services.wealth import analytics

    return [dict(row) for row in analytics.list_portfolios(conn)]


@router.get("/timeseries")
def api_wealth_timeseries(v: dict = Depends(view), conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Chart lines for every portfolio, total net worth first and the benchmark last, rebased at `start`."""
    from ..services.wealth import analytics

    return analytics.to_jsonable(_guard(analytics.timeseries, conn, **v))


@router.get("/leaderboard")
def api_wealth_leaderboard(v: dict = Depends(view), conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    from ..services.wealth import analytics

    board = _guard(analytics.leaderboard, conn, **v)
    rows = board.reset_index().to_dict("records") if len(board) else []
    return analytics.to_jsonable({**v, "rows": rows})


@router.get("/portfolios/{portfolio_id}/holdings")
def api_wealth_holdings(portfolio_id: str, conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    from ..services.wealth import analytics

    return analytics.to_jsonable(_guard(analytics.holdings, conn, portfolio_id))


@router.get("/portfolios/{portfolio_id}/transactions")
def api_wealth_transactions(portfolio_id: str, limit: int = Query(200, ge=1, le=5000),
                            conn: sqlite3.Connection = Depends(get_db_conn)) -> list[dict]:
    """The portfolio's ledger rows, newest first."""
    from ..services.wealth import analytics
    from ..services.wealth.ledger import load_ledger

    ledger = load_ledger(conn, portfolio_id).tail(limit).iloc[::-1]
    ledger["timestamp"] = ledger["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%S")
    return analytics.to_jsonable(ledger.drop(columns=["day"]).to_dict("records"))


@router.delete("/portfolios/{portfolio_id}")
def api_wealth_delete_portfolio(portfolio_id: str, conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Delete a portfolio and its ledger rows (the shared price cache stays)."""
    if not _portfolio_exists(conn, portfolio_id):
        raise HTTPException(404, "התיק לא נמצא")
    deleted = conn.execute("DELETE FROM wealth_transactions WHERE portfolio_id = ?", (portfolio_id,)).rowcount
    conn.execute("DELETE FROM wealth_portfolios WHERE id = ?", (portfolio_id,))
    conn.commit()
    return {"deleted_rows": deleted}


# -- market data --------------------------------------------------------------

class RefreshIn(BaseModel):
    tickers: list[str] = Field(default_factory=list, description="extra tickers; held ones are always included")
    start: dt.date | None = None


@router.post("/market/refresh")
def api_wealth_market_refresh(body: RefreshIn | None = None,
                              conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Pull missing closes from Yahoo Finance for every traded ticker, the benchmark and USD/ILS."""
    from ..services.wealth import market

    body = body or RefreshIn()
    try:
        written = market.refresh_all(conn, body.tickers, body.start)
    except Exception as exc:  # network / Yahoo failure
        raise HTTPException(502, f"רענון השערים נכשל: {exc}") from exc
    return {"written": written}


# -- imports ------------------------------------------------------------------

def _mapping(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(422, f"מיפוי העמודות אינו JSON תקין: {exc}") from exc


def _hebrew_row(error: str) -> str:
    """The engine names a bad row "row 6: ..."; the page shows "שורה 6: ..."."""
    return re.sub(r"^row (\d+):", r"שורה \1:", error)


def _import_response(result) -> dict:
    if not result.ok:
        raise HTTPException(422, {"message": _NOTHING_IMPORTED, "errors": [_hebrew_row(e) for e in result.errors]})
    return {"inserted": result.inserted, "duplicates": result.duplicates, "tickers": result.tickers}


@router.post("/import/ibi")
async def api_wealth_import_ibi(file: UploadFile = File(...), portfolio_id: str = Form("ibi-spark"),
                                mapping: str | None = Form(None),
                                conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """IBI Spark CSV/Excel export. `mapping` is optional JSON: {"price": "<header in the file>", ...}.

    All-or-nothing: one unreadable row and nothing is written (422 with every bad row).
    """
    from ..services.wealth import importers

    content = await file.read()
    filename = file.filename or "upload.csv"
    columns = _mapping(mapping)
    frame = _guard(importers.read_table, content, filename)
    try:
        importers.ensure_fx_cover(conn, frame, columns)  # first import: fetch USD/ILS for the file's dates
    except importers.FxUnavailable as exc:
        raise HTTPException(502, _NO_FX_FOR_FILE) from exc
    except ValueError as exc:  # a mapped column that is not in the file
        raise HTTPException(400, str(exc)) from exc
    result = _guard(importers.import_ibi, conn, content, filename, portfolio_id,
                    IBI_PORTFOLIO_NAME, mapping=columns)
    return _import_response(result)


@router.post("/import/ibi-statement")
async def api_wealth_import_ibi_statement(file: list[UploadFile] = File(...), portfolio_id: str = Form("ibi-spark"),
                                          conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """IBI's monthly PDF statements, one or many, old or new: each settles on its own date.

    Files are imported oldest first, each in its own transaction; one that fails does not
    stop the others (`failed`). Each portfolio day ends up worth its statement's total;
    what the movement lines cannot explain is closed with estimated rows (`estimated`).
    With nothing imported at all, the first failure is the answer.
    """
    from ..services.wealth import statement

    failed: list[tuple[int, int, str, str]] = []  # upload index, status, filename, detail
    parsed = []
    for index, upload in enumerate(file):
        filename = upload.filename or "statement.pdf"
        content = await upload.read()
        try:
            lines = statement.extract_lines(content)
        except ValueError:
            failed.append((index, 422, filename, _UNREADABLE_PDF))
            continue
        try:
            parsed.append((index, filename, statement.parse_statement(lines)))
        except statement.StatementError:
            failed.append((index, 422, filename, _NOT_A_STATEMENT))

    results = []
    for index, filename, st in sorted(parsed, key=lambda item: (item[2].date, item[0])):
        try:
            result = statement.import_statement(conn, st, portfolio_id, IBI_PORTFOLIO_NAME)
        except statement.NoLaterStatement as exc:
            day = exc.date.strftime("%d/%m/%Y")
            failed.append((index, 422, filename,
                           f"אחרי {day} יש בתיק רק תנועות מקובץ, בלי דוח חודשי — אי אפשר לשבץ דוח באמצע"))
            continue
        except ValueError as exc:
            failed.append((index, 400, filename, str(exc)))
            continue
        except RuntimeError as exc:  # the books did not close on the statement's total: nothing was written
            failed.append((index, 500, filename, f"הדוח לא התאזן, לא נשמר דבר. {exc}"))
            continue
        results.append({"filename": filename, **result})

    failed.sort(key=lambda item: item[0])
    if not results and failed:
        _index, status, _filename, detail = failed[0]
        raise HTTPException(status, detail)
    return {"statements": results,
            "failed": [{"filename": filename, "detail": detail} for _i, _s, filename, detail in failed]}


@router.post("/import/provident")
async def api_wealth_import_provident(file: UploadFile = File(...), portfolio_id: str = Form("harel-gemel"),
                                      mapping: str | None = Form(None),
                                      conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Provident statements as CSV or JSON records: date, balance, deposit[, management_fee, deposit_fee]."""
    from ..services.wealth import importers

    content = await file.read()
    frame = _guard(importers.read_table, content, file.filename or "upload.csv")
    statements = _guard(importers.parse_statements, frame, _mapping(mapping))
    return _import_response(_guard(importers.import_statements, conn, statements, portfolio_id,
                                   PROVIDENT_PORTFOLIO_NAME))


class ProvidentEntry(BaseModel):
    portfolio_id: str = "harel-gemel"
    date: dt.date
    balance: float = Field(gt=0)
    deposit: float = Field(0, ge=0)
    management_fee: float | None = Field(None, ge=0)
    deposit_fee: float | None = Field(None, ge=0)


@router.post("/provident/entry")
def api_wealth_provident_entry(body: ProvidentEntry, conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Manual quick entry of one provident statement."""
    from ..services.wealth import importers

    statement = importers.Statement(body.date.isoformat(), body.balance, body.deposit,
                                    body.management_fee, body.deposit_fee)
    return _import_response(_guard(importers.import_statements, conn, [statement], body.portfolio_id,
                                   PROVIDENT_PORTFOLIO_NAME))


# -- shadow broker (paper models) ------------------------------------------------

class ShadowCreate(BaseModel):
    id: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9\-_]*$")
    name: str = Field(min_length=1)
    description: str = ""
    initial_deposit_ils: float = Field(0, ge=0)
    at: str | None = None


class OrderIn(BaseModel):
    portfolio_id: str
    action: str = Field(pattern="^(BUY|SELL|DEPOSIT|WITHDRAWAL)$")
    ticker: str | None = None
    quantity: float | None = Field(None, gt=0)
    notional_ils: float | None = Field(None, gt=0)
    price: float | None = Field(None, gt=0)
    currency: str = Field("USD", pattern="^(USD|ILS)$")
    at: str | None = None


class TargetIn(BaseModel):
    portfolio_id: str
    weights: dict[str, float]
    currency: str = Field("USD", pattern="^(USD|ILS)$")
    at: str | None = None


def _broker(conn: sqlite3.Connection, portfolio_id: str):
    from ..services.wealth.shadow import ShadowBroker

    if not _portfolio_exists(conn, portfolio_id):
        raise HTTPException(404, f"אין תיק בשם {portfolio_id}")
    return _guard(ShadowBroker, portfolio_id, conn=conn)


@router.post("/shadow/portfolios", status_code=201)
@public
def api_wealth_shadow_create(body: ShadowCreate, _caller: None = Depends(_strategy_caller),
                             conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    from ..services.wealth.ledger import ensure_portfolio
    from ..services.wealth.shadow import ShadowBroker

    if _portfolio_exists(conn, body.id):
        raise HTTPException(409, f"כבר יש תיק בשם {body.id}")
    ensure_portfolio(conn, body.id, body.name, "SHADOW", body.description)
    conn.commit()
    rows = []
    if body.initial_deposit_ils > 0:
        try:
            rows = _guard(ShadowBroker(body.id, conn=conn).deposit, body.initial_deposit_ils, at=body.at)
        except HTTPException:
            # No half-made portfolio: without its opening deposit it is not created at all.
            conn.execute("DELETE FROM wealth_transactions WHERE portfolio_id = ?", (body.id,))
            conn.execute("DELETE FROM wealth_portfolios WHERE id = ?", (body.id,))
            conn.commit()
            raise
    return {"id": body.id, "rows": rows}


@router.post("/shadow/orders")
@public
def api_wealth_shadow_order(body: OrderIn, _caller: None = Depends(_strategy_caller),
                            conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Execute a paper order; returns the ledger rows it produced (trade + its cost rows)."""
    broker = _broker(conn, body.portfolio_id)
    if body.action in ("BUY", "SELL") and not body.ticker:
        raise HTTPException(422, "לקנייה או מכירה צריך נייר (ticker)")
    if body.action == "BUY":
        rows = _guard(broker.buy, body.ticker, body.quantity, body.notional_ils, body.at, body.price, body.currency)
    elif body.action == "SELL":
        rows = _guard(broker.sell, body.ticker, body.quantity, body.at, body.price)
    else:
        amount = body.notional_ils or body.quantity
        if not amount:
            raise HTTPException(422, "להפקדה או משיכה צריך סכום (notional_ils)")
        rows = _guard(broker.deposit if body.action == "DEPOSIT" else broker.withdraw, amount, body.at)
    return {"rows": rows, "cash_ils": broker.cash_ils, "positions": broker.positions}


@router.post("/shadow/target-weights")
@public
def api_wealth_shadow_targets(body: TargetIn, _caller: None = Depends(_strategy_caller),
                              conn: sqlite3.Connection = Depends(get_db_conn)) -> dict:
    """Rebalance a paper model to fractions of its equity (the remainder stays in cash)."""
    broker = _broker(conn, body.portfolio_id)
    rows = _guard(broker.target_weights, body.weights, body.at, body.currency)
    return {"rows": rows, "cash_ils": broker.cash_ils, "positions": broker.positions}
