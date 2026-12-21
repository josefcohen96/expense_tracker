"""כספים בדפדוף (/finances/flow): one payload for the full-screen phone page.

Up to 12 months ending with the current one. "Expense" means the same as on the other finance
pages: a negative amount, outside the income and savings categories, paid by the household.
Everything is derived from the rows; only the monthly goal is stored (system_settings).
"""
from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from ..api.transactions import INCOME_CATEGORIES
from ..recurrence import compute_next_charge_date, get_meta, parse_date, set_meta
from .fixed_income import FREQUENCIES
from .hebrew_dates import HEBREW_MONTHS
from .people import household
from .quick_add import CATEGORY_EMOJI

GOAL_KEY = "monthly_expense_goal"
DEFAULT_GOAL = 18000
GOAL_RANGE = (100, 1_000_000)

MAX_MONTHS = 12
MAX_BUBBLES = 9
OTHER = "כל השאר"
UPCOMING_DAYS = 45

CATEGORY_COLORS = {
    "הוצאות בית": "#0a6cff", "חתונה": "#d6246e", "אוכל בחוץ": "#d45500", "רכב": "#5b5b66",
    "פנאי": "#7a4fd0", "בריאות": "#0b7f8c", "תחבורה": "#946200",
}
SPARE_COLORS = ("#c2261c", "#3f6b2a", "#1f4f8f", "#8a3b72", "#6b4f3a")
# (background, ink)
CARD_COLORS = (("#0a84ff", "#ffffff"), ("#ff9f0a", "#1d1100"), ("#e0245e", "#ffffff"), ("#f2f2f7", "#111111"))
INCOME_CARD = ("#64d2ff", "#00202e")


def get_goal(conn: sqlite3.Connection) -> int:
    try:
        return int(get_meta(conn, GOAL_KEY) or DEFAULT_GOAL)
    except ValueError:
        return DEFAULT_GOAL


def set_goal(conn: sqlite3.Connection, goal: float) -> int:
    if not math.isfinite(goal) or not GOAL_RANGE[0] <= goal <= GOAL_RANGE[1]:
        raise ValueError("goal out of range")
    set_meta(conn, GOAL_KEY, str(round(goal)))
    conn.commit()
    return round(goal)


def _expenses(conn: sqlite3.Connection, user_ids: list[int], since: str, until: str) -> list[sqlite3.Row]:
    income = ",".join("?" for _ in INCOME_CATEGORIES)
    users = ",".join("?" for _ in user_ids)
    return conn.execute(
        f"""
        SELECT substr(t.date, 1, 7) AS month, -t.amount AS amount, t.user_id, t.recurrence_id,
               c.name AS category, COALESCE(NULLIF(TRIM(t.notes), ''), r.name, c.name) AS name
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        LEFT JOIN recurrences r ON r.id = t.recurrence_id
        WHERE t.amount < 0 AND t.date >= ? AND t.date < ?
          AND t.user_id IN ({users}) AND c.name NOT IN ({income}) AND COALESCE(c.is_saving, 0) = 0
        """,
        (since, until, *user_ids, *INCOME_CATEGORIES),
    ).fetchall()


def _months(rows: list[sqlite3.Row], window: list[str]) -> list[str]:
    """The window without the empty months before the first expense; the current month always stays."""
    first = min((r["month"] for r in rows), default=window[-1])
    return [ym for ym in window if ym >= first]


def _upcoming(conn: sqlite3.Connection, user_ids: list[int], today: date) -> tuple[list[dict[str, Any]], float]:
    """(one card per active rule, at its next date; all the charges still due this month). No savings."""
    users = ",".join("?" for _ in user_ids)
    rules = conn.execute(
        f"""
        SELECT r.*, c.name AS category FROM recurrences r JOIN categories c ON c.id = r.category_id
        WHERE r.active = 1 AND r.next_charge_date IS NOT NULL AND r.user_id IN ({users})
          AND COALESCE(c.is_saving, 0) = 0
        """,
        user_ids,
    ).fetchall()
    month_end = (today.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    horizon = max(month_end, today + timedelta(days=UPCOMING_DAYS))
    found: dict[int, tuple[date, sqlite3.Row]] = {}
    due_this_month = 0.0
    for rule in rules:
        try:
            due = parse_date(rule["next_charge_date"])
        except ValueError:
            continue
        while due <= horizon:
            if due > today:
                found.setdefault(rule["id"], (due, rule))
                if due <= month_end and rule["category"] not in INCOME_CATEGORIES:
                    due_this_month += abs(rule["amount"])
            due = compute_next_charge_date(due, rule["frequency"], rule["day_of_month"], rule["weekday"])
    cards, expenses = [], 0
    for due, rule in sorted(found.values(), key=lambda x: (x[0], x[1]["id"])):
        is_income = rule["category"] in INCOME_CATEGORIES
        bg, ink = INCOME_CARD if is_income else CARD_COLORS[expenses % len(CARD_COLORS)]
        expenses += not is_income
        cards.append({
            "name": rule["name"], "amount": round(abs(rule["amount"]), 2), "date": f"{due.day}.{due.month}",
            "category": rule["category"], "every": FREQUENCIES.get(rule["frequency"], ""),
            "income": is_income, "bg": bg, "ink": ink,
        })
    return cards, round(due_this_month, 2)


def build(conn: sqlite3.Connection, today: date | None = None, month: str | None = None) -> dict[str, Any]:
    today = today or date.today()
    people = household(conn)
    user_ids = [p["id"] for p in people]
    base = today.year * 12 + today.month - 1
    window = [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(base - MAX_MONTHS + 1, base + 1)]
    until = f"{(base + 1) // 12:04d}-{(base + 1) % 12 + 1:02d}-01"
    rows = _expenses(conn, user_ids, f"{window[0]}-01", until)
    months = _months(rows, window)
    index = {ym: i for i, ym in enumerate(months)}

    whole: dict[str, float] = defaultdict(float)
    for r in rows:
        whole[r["category"]] += r["amount"]
    ranked = sorted(whole, key=lambda c: (-whole[c], c))
    shown = ranked if len(ranked) <= MAX_BUBBLES else ranked[:MAX_BUBBLES - 1]

    totals = [0.0] * len(months)
    paid = [[0.0] * len(months) for _ in people]
    values: dict[str, list[float]] = defaultdict(lambda: [0.0] * len(months))
    names: dict[tuple[str, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    biggest: list[tuple[float, str] | None] = [None] * len(months)
    for r in rows:
        i, amount = index[r["month"]], r["amount"]
        bubble = r["category"] if r["category"] in shown else OTHER
        totals[i] += amount
        paid[user_ids.index(r["user_id"])][i] += amount
        values[bubble][i] += amount
        names[bubble, i][r["name"]] += amount
        if r["recurrence_id"] is None and (biggest[i] is None or amount > biggest[i][0]):
            biggest[i] = (amount, r["name"])

    spare = iter(SPARE_COLORS * MAX_BUBBLES)
    upcoming, due_this_month = _upcoming(conn, user_ids, today)
    bubbles = shown + ([OTHER] if len(shown) < len(ranked) else [])
    return {
        "goal": get_goal(conn),
        "goal_range": GOAL_RANGE,
        "today": today.day,
        "start": index.get(month or "", len(months) - 1),
        "months": [{
            "key": ym,
            "label": HEBREW_MONTHS[int(ym[5:]) - 1],
            "days": ((date(int(ym[:4]), int(ym[5:]), 1) + timedelta(days=32)).replace(day=1)
                     - timedelta(days=1)).day,
            "total": round(totals[i], 2),
            "biggest": {"name": biggest[i][1], "amount": round(biggest[i][0], 2)} if biggest[i] else None,
        } for i, ym in enumerate(months)],
        "categories": [{
            "name": name, "emoji": CATEGORY_EMOJI.get(name, ""), "color": CATEGORY_COLORS.get(name) or next(spare),
            "values": [round(v, 2) for v in values[name]],
            "top": [
                [[n, round(a, 2)] for n, a in sorted(names[name, i].items(), key=lambda x: (-x[1], x[0]))[:3]]
                for i in range(len(months))
            ],
        } for name in bubbles],
        "people": [{"name": p["display"], "values": [round(v, 2) for v in paid[k]]} for k, p in enumerate(people)],
        "upcoming": upcoming,
        "due_this_month": due_this_month,
    }
