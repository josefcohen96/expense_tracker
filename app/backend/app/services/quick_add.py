"""What an expense is offered first: categories and accounts in the order this person uses them.

Shared by the quick-add sheet (`/api/quick-add/options`) and the iPhone shortcut
(`/api/shortcut/{token}/categories`), so the two lists cannot drift.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from ..api.transactions import INCOME_CATEGORIES
from .people import default_account_id

# How far back "the user's own frequency" looks when ordering categories.
FREQUENCY_WINDOW_DAYS = 180

CATEGORY_EMOJI = {
    "סופר": "🛒", "קניות": "🛍️", "רכב": "🚗", "דלק": "⛽", "תחבורה": "🚌",
    "אוכל בחוץ": "🍽️", "מסעדות": "🍽️", "חתונה": "💍", "שיפוץ": "🏡",
    "הוצאות בית": "🏠", "בריאות": "🩺", "פנאי": "🎉", "חסכונות": "🐷",
    "ביגוד": "👕", "חשבונות": "🧾", "מתנות": "🎁", "ביטוח": "🛡️",
    "תקשורת": "📱", "חינוך": "📚", "חיות": "🐾",
}


def _since() -> str:
    return (date.today() - timedelta(days=FREQUENCY_WINDOW_DAYS)).isoformat()


def ordered_expense_categories(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """Expense categories (no income), most used by `user_id` lately first, then overall use, then name."""
    income = ",".join("?" for _ in INCOME_CATEGORIES)
    return conn.execute(
        f"""
        SELECT c.id, c.name,
               SUM(CASE WHEN t.user_id = ? AND t.date >= ? THEN 1 ELSE 0 END) AS mine,
               COUNT(t.id) AS overall
        FROM categories c
        LEFT JOIN transactions t ON t.category_id = c.id AND t.recurrence_id IS NULL
        WHERE c.name NOT IN ({income})
        GROUP BY c.id
        ORDER BY mine DESC, overall DESC, c.name
        """,
        (user_id, _since(), *INCOME_CATEGORIES),
    ).fetchall()


def accounts_by_use(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """Every account with how often `user_id` used it lately (`mine`), in id order."""
    return conn.execute(
        """
        SELECT a.id, a.name,
               SUM(CASE WHEN t.user_id = ? AND t.date >= ? THEN 1 ELSE 0 END) AS mine
        FROM accounts a
        LEFT JOIN transactions t ON t.account_id = a.id
        GROUP BY a.id
        ORDER BY a.id
        """,
        (user_id, _since()),
    ).fetchall()


def default_account(conn: sqlite3.Connection, user: Any, accounts: list[sqlite3.Row]) -> int | None:
    """The account a new expense starts on: the configured one, else the most used, else the credit card."""
    fallback = None
    if accounts:
        by_use = max(accounts, key=lambda a: a["mine"] or 0)
        credit = next((a for a in accounts if a["name"] == "כרטיס אשראי"), None)
        fallback = (by_use if by_use["mine"] else (credit or accounts[0]))["id"]
    return default_account_id(conn, user) or fallback
