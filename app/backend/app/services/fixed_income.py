"""הכנסות קבועות: fixed income (a salary) that is booked by the recurrence engine.

A fixed income is an ordinary `recurrences` row whose category is an income category; the
engine books it as a positive amount. It may start in the past: every period since the start
date is then filled in at once by `apply_recurring()`.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import date
from typing import Any

from .. import recurrence
from ..recurrence import compute_next_charge_date, format_date, parse_date

FREQUENCIES = {"monthly": "כל חודש", "weekly": "כל שבוע", "yearly": "כל שנה"}
EARLIEST_START = date(2000, 1, 1)

# Income categories, as in api.transactions.INCOME_CATEGORIES.
IS_INCOME_SQL = "r.category_id IN (SELECT id FROM categories WHERE name IN ('משכורת', 'קליניקה'))"
IS_EXPENSE_SQL = f"NOT {IS_INCOME_SQL}"


def _valid_amount(amount: float) -> float:
    amount = abs(float(amount))
    if not math.isfinite(amount) or amount == 0:
        raise ValueError("amount must be a positive number")
    return amount


def _schedule(start: date, frequency: str) -> tuple[int | None, int | None]:
    """(day_of_month, weekday) implied by the start date."""
    if frequency not in FREQUENCIES:
        raise ValueError(f"unknown frequency: {frequency}")
    if start < EARLIEST_START:
        raise ValueError("start date is too far back")
    return (start.day if frequency == "monthly" else None,
            start.weekday() if frequency == "weekly" else None)


def due_dates(start: date, frequency: str, until: date) -> tuple[list[date], date]:
    """Every date due from `start` to `until` (inclusive), and the first one after it."""
    day_of_month, weekday = _schedule(start, frequency)
    dates, due = [], start
    while due <= until:
        dates.append(due)
        due = compute_next_charge_date(due, frequency, day_of_month, weekday)
    return dates, due


def _already_booked(
    conn: sqlite3.Connection, dates: list[date], frequency: str, category_id: int, user_id: int
) -> list[date]:
    """Due dates whose period already has an income typed in by hand (same person and category).

    A salary rarely lands on the exact day, so monthly and yearly compare the month.
    """
    if not dates:
        return []
    size = 10 if frequency == "weekly" else 7
    booked = {
        row[0] for row in conn.execute(
            "SELECT DISTINCT substr(date, 1, ?) FROM transactions "
            "WHERE amount > 0 AND recurrence_id IS NULL AND category_id = ? AND user_id = ?",
            (size, category_id, user_id),
        )
    }
    return [d for d in dates if format_date(d)[:size] in booked]


def preview(
    conn: sqlite3.Connection, start: date, frequency: str, category_id: int, user_id: int,
    today: date | None = None,
) -> dict[str, Any]:
    """What `create` would book right now, for the line under the form."""
    dates, next_due = due_dates(start, frequency, today or date.today())
    return {
        "count": len(dates),
        "existing": len(_already_booked(conn, dates, frequency, category_id, user_id)),
        "last": format_date(dates[-1]) if dates else None,
        "next": format_date(next_due),
    }


def create(
    conn: sqlite3.Connection, *, name: str | None, amount: float, start: date, frequency: str,
    category_id: int, user_id: int, skip_existing: bool = True,
) -> dict[str, int]:
    """Save the rule and book every period from `start` until today."""
    amount = _valid_amount(amount)
    day_of_month, weekday = _schedule(start, frequency)
    category = conn.execute(
        "SELECT name FROM categories WHERE id = ? AND name IN ('משכורת', 'קליניקה')", (category_id,)
    ).fetchone()
    if not category:
        raise ValueError("not an income category")

    dates, _next = due_dates(start, frequency, date.today())
    skipped = _already_booked(conn, dates, frequency, category_id, user_id) if skip_existing else []

    rec_id = conn.execute(
        "INSERT INTO recurrences (name, amount, category_id, user_id, frequency, day_of_month, weekday, "
        "next_charge_date, active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
        ((name or "").strip() or category[0], amount, category_id, user_id, frequency, day_of_month, weekday,
         format_date(start)),
    ).lastrowid
    conn.executemany(
        "INSERT INTO recurrence_skips (recurrence_id, period_key) VALUES (?, ?)",
        [(rec_id, format_date(d)) for d in skipped],
    )
    conn.commit()  # apply_recurring opens its own connection
    recurrence.apply_recurring()
    return {"id": rec_id, "added": len(dates) - len(skipped), "skipped": len(skipped)}


def list_all(conn: sqlite3.Connection, user_ids: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT r.id, r.name, ABS(r.amount) AS amount, r.frequency, r.next_charge_date, r.active,
               u.name AS user_name, COUNT(t.id) AS booked, MIN(t.date) AS first_date
        FROM recurrences r
        LEFT JOIN users u ON r.user_id = u.id
        LEFT JOIN transactions t ON t.recurrence_id = r.id
        WHERE {IS_INCOME_SQL} AND r.user_id IN ({user_ids})
        GROUP BY r.id
        ORDER BY r.active DESC, r.id DESC
        """
    ).fetchall()
    return [dict(r, frequency_label=FREQUENCIES.get(r["frequency"], r["frequency"])) for r in rows]


def _get(conn: sqlite3.Connection, rec_id: int) -> sqlite3.Row:
    row = conn.execute(f"SELECT r.* FROM recurrences r WHERE r.id = ? AND {IS_INCOME_SQL}", (rec_id,)).fetchone()
    if not row:
        raise LookupError(rec_id)
    return row


def change_amount(conn: sqlite3.Connection, rec_id: int, amount: float, since: date) -> int:
    """A raise: the new amount holds from `since` on. Rows corrected by hand keep their amount."""
    rec = _get(conn, rec_id)
    amount = _valid_amount(amount)
    if format_date(since) > rec["next_charge_date"]:
        raise ValueError("a raise cannot start after the next payment")
    changed = conn.execute(
        "UPDATE transactions SET amount = ? WHERE recurrence_id = ? AND date >= ? AND amount = ?",
        (amount, rec_id, format_date(since), abs(rec["amount"])),
    ).rowcount
    conn.execute("UPDATE recurrences SET amount = ? WHERE id = ?", (amount, rec_id))
    conn.commit()
    return changed


def set_active(conn: sqlite3.Connection, rec_id: int, active: bool) -> None:
    """Stop, or resume from now on: the periods that passed while stopped are not filled in."""
    rec = _get(conn, rec_id)
    due = parse_date(rec["next_charge_date"])
    if active and not rec["active"]:
        while due < date.today():
            due = compute_next_charge_date(due, rec["frequency"], rec["day_of_month"], rec["weekday"])
    conn.execute(
        "UPDATE recurrences SET active = ?, next_charge_date = ? WHERE id = ?",
        (1 if active else 0, format_date(due), rec_id),
    )
    conn.commit()
    if active:
        recurrence.apply_recurring()


def delete(conn: sqlite3.Connection, rec_id: int) -> None:
    """Remove the rule together with everything it booked."""
    _get(conn, rec_id)
    conn.execute("DELETE FROM transactions WHERE recurrence_id = ?", (rec_id,))
    conn.execute("DELETE FROM recurrence_skips WHERE recurrence_id = ?", (rec_id,))
    conn.execute("DELETE FROM recurrences WHERE id = ?", (rec_id,))
    conn.commit()
