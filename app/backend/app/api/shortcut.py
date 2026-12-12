"""בלי לפתוח: the iPhone Shortcut that adds an expense without opening the app.

Two @public routes take the person's own link (`/api/shortcut/{token}/...`, see
services/shortcut_link.py) instead of a session; every answer they give is plain text
or a plain JSON list, because the Shortcuts app shows the raw body as a notification.
`POST /api/shortcut/rotate` (session) replaces the link and undoes that once.
"""
from __future__ import annotations

import math
import re
import sqlite3
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from ..auth import public
from ..db import get_db_conn
from ..services import card_statement, shortcut_link
from ..services.auth_middleware import request_user
from ..services.people import find_person, household
from ..services.quick_add import CATEGORY_EMOJI, accounts_by_use, default_account, ordered_expense_categories
from .transactions import _import_categories, _invalidate_stats_cache

router = APIRouter(prefix="/api/shortcut", tags=["shortcut"])

BAD_LINK = "הקישור לא תקין"
BAD_AMOUNT = "סכום לא תקין"
UNKNOWN_CATEGORY = "קטגוריה לא מוכרת"

MAX_AMOUNT = 1_000_000
MAX_NOTE = 120

_LEADING_NON_WORD = re.compile(r"^[^\w]+")
_PLAIN_NUMBER = re.compile(r"\d+(\.\d+)?")
_THOUSANDS = re.compile(r"\d{1,3}(,\d{3})+")
_DECIMAL_COMMA = re.compile(r"\d+,\d{1,2}")


def _text(message: str, status_code: int) -> PlainTextResponse:
    """The whole body is the Hebrew message, so the phone's notification shows exactly it."""
    return PlainTextResponse(message, status_code=status_code, media_type="text/plain; charset=utf-8")


def parse_amount(value: Any) -> float | None:
    """A positive amount up to 1,000,000 from a number or a string like "45", "45.5", "45,5", "₪45"."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value
        for junk in ("₪", "‎", "‏", " ", " "):
            text = text.replace(junk, "")
        if "," in text:
            if "." in text or _THOUSANDS.fullmatch(text):
                text = text.replace(",", "")
            elif _DECIMAL_COMMA.fullmatch(text):
                text = text.replace(",", ".")
            else:
                return None
        if not _PLAIN_NUMBER.fullmatch(text):
            return None
        number = float(text)
    else:
        return None
    if not math.isfinite(number):
        return None
    number = round(number, 2)
    if number <= 0 or number > MAX_AMOUNT:
        return None
    return number


def shekels(value: float) -> str:
    """₪1,230 when whole, else ₪45.50."""
    value = round(value, 2)
    if value == int(value):
        return f"₪{int(value):,}"
    return f"₪{value:,.2f}"


def _category_label(name: str) -> str:
    emoji = CATEGORY_EMOJI.get(name, "")
    return f"{emoji} {name}" if emoji else name


def _match_category(raw: Any, categories: list[sqlite3.Row]) -> sqlite3.Row | None:
    """A category the shortcut named: "🍽️ אוכל בחוץ", "אוכל בחוץ" or an id. Income is never among them."""
    if isinstance(raw, bool):
        return None
    text = _LEADING_NON_WORD.sub("", str(raw).strip()).strip()
    if not text:
        return None
    if text.isdigit():
        return next((c for c in categories if c["id"] == int(text)), None)
    return next((c for c in categories if str(c["name"]).strip() == text), None)


async def _read_body(request: Request) -> dict:
    """The shortcut sends JSON; a form body is accepted too."""
    ctype = (request.headers.get("content-type") or "").lower()
    if "form" in ctype:
        try:
            form = await request.form()
        except Exception:
            return {}
        return {k: v for k, v in form.items() if isinstance(v, str)}
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


@router.get("/{token}/categories")
@public
async def api_shortcut_categories(
    token: str,
    db_conn: sqlite3.Connection = Depends(get_db_conn),
):
    """The categories for the shortcut's list, in the person's own order, as "{emoji} {name}"."""
    person = shortcut_link.user_from_token(db_conn, token)
    if not person:
        return _text(BAD_LINK, 401)
    rows = ordered_expense_categories(db_conn, person["id"])
    return JSONResponse(content=[_category_label(c["name"]) for c in rows])


@router.post("/{token}/expense")
@public
async def api_shortcut_expense(
    token: str,
    request: Request,
    db_conn: sqlite3.Connection = Depends(get_db_conn),
):
    """Add one expense for the link's owner, dated today, and answer with where the month stands."""
    person = shortcut_link.user_from_token(db_conn, token)
    if not person:
        return _text(BAD_LINK, 401)

    body = await _read_body(request)
    amount = parse_amount(body.get("amount"))
    if amount is None:
        return _text(BAD_AMOUNT, 400)

    note = str(body.get("note") or "").strip()[:MAX_NOTE].strip() or None

    categories = _import_categories(db_conn)
    raw_category = body.get("category")
    guessed = False
    if raw_category is None or (isinstance(raw_category, str) and not raw_category.strip()):
        category_id, source = card_statement.guess_category(db_conn, note or "", None, categories)
        category = next((c for c in categories if c["id"] == category_id), None)
        guessed = source == "fallback"
    else:
        category = _match_category(raw_category, categories)
    if category is None:
        return _text(UNKNOWN_CATEGORY, 400)

    today = date.today().isoformat()
    account_id = default_account(db_conn, person["name"], accounts_by_use(db_conn, person["id"]))
    db_conn.execute(
        "INSERT INTO transactions (date, amount, category_id, user_id, account_id, notes, tags) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (today, -abs(amount), category["id"], person["id"], account_id, note),
    )
    db_conn.commit()
    _invalidate_stats_cache()

    month_total = db_conn.execute(
        "SELECT COALESCE(SUM(-amount), 0) FROM transactions "
        "WHERE category_id = ? AND amount < 0 AND substr(date, 1, 7) = ?",
        (category["id"], today[:7]),
    ).fetchone()[0]

    name = str(category["name"]).strip()
    first = f"נשמר {shekels(amount)} · {name}" + (" (ניחוש)" if guessed else "")
    second = f"החודש: {shekels(month_total)} על {name}"
    return _text(f"{first}\n{second}", 200)


@router.post("/rotate")
async def api_shortcut_rotate(
    request: Request,
    db_conn: sqlite3.Connection = Depends(get_db_conn),
) -> JSONResponse:
    """Replace the logged-in person's links (`{}`), or put the previous ones back (`{"restore": n}`)."""
    user = request_user(request)
    if not shortcut_link.can_use(user) or not find_person(household(db_conn), user):
        raise HTTPException(status_code=403, detail="אין לך הרשאה לפעולה הזו")
    body = await _read_body(request)
    if "restore" in body:
        version = body.get("restore")
        if not isinstance(version, int) or isinstance(version, bool):
            raise HTTPException(status_code=400, detail="אי אפשר להחזיר את הקישורים האלה")
        try:
            token, version = shortcut_link.restore(db_conn, user, version)
        except ValueError:
            raise HTTPException(status_code=400, detail="אי אפשר להחזיר את הקישורים האלה") from None
    else:
        token, version = shortcut_link.rotate(db_conn, user)
    return JSONResponse(content={"token": token, "version": version})
