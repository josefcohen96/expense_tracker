"""Aggregate reads for the mobile shell: the היום queue and the quick-add sheet's options."""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Request

from ..db import get_db_conn
from ..services.access import can_access_renovation, can_edit_renovation
from ..services.people import find_person, household
from ..services.quick_add import (
    CATEGORY_EMOJI,
    accounts_by_use,
    default_account,
    ordered_expense_categories,
)
from ..services.today import build_today

router = APIRouter(prefix="/api", tags=["today"])

WEDDING_TASK_CATEGORIES = (
    ("vendors", "ספקים"), ("guests", "מוזמנים"), ("venue", "מקום"),
    ("logistics", "לוגיסטיקה"), ("attire", "לבוש"), ("general", "כללי"),
)


def _session_user(request: Request) -> Any:
    return getattr(request.state, "user", None) or request.session.get("user")


@router.get("/today")
async def today_summary(request: Request, db_conn: sqlite3.Connection = Depends(get_db_conn)):
    """Everything the היום screen shows, in one read."""
    return build_today(db_conn, _session_user(request))


@router.get("/quick-add/options")
async def quick_add_options(request: Request, db_conn: sqlite3.Connection = Depends(get_db_conn)):
    """Pickers for the quick-add sheet, ordered by what this user actually uses."""
    user = _session_user(request)
    people = household(db_conn)
    me = find_person(people, user) or (people[0] if people else None)
    my_id = me["id"] if me else 0

    categories = ordered_expense_categories(db_conn, my_id)
    accounts = accounts_by_use(db_conn, my_id)

    return {
        "today": date.today().isoformat(),
        "me": me,
        "people": people,
        "categories": [
            {"id": c["id"], "name": c["name"], "emoji": CATEGORY_EMOJI.get(c["name"], "")}
            for c in categories
        ],
        "accounts": [{"id": a["id"], "name": a["name"]} for a in accounts],
        "default_account_id": default_account(db_conn, user, accounts),
        "wedding_categories": [{"key": k, "label": v} for k, v in WEDDING_TASK_CATEGORIES],
        # Renovation tasks can be added from the sheet only by users who may edit them.
        "renovation": can_access_renovation(user) and can_edit_renovation(user),
    }
