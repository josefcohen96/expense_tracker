"""הכנסות קבועות: a salary from a past date, booked by the recurrence engine."""
from datetime import date

import pytest

from app.backend.app import recurrence
from app.backend.app.services import fixed_income as fi

TODAY = date.today()


def months_ago(n, day=1):
    total = TODAY.year * 12 + TODAY.month - 1 - n
    return date(total // 12, total % 12 + 1, day)


@pytest.fixture()
def ids(app_client, db_conn):
    def one(sql):
        return db_conn.execute(sql).fetchone()[0]

    def clean():
        for table in ("transactions", "recurrence_skips", "recurrences"):
            db_conn.execute(f"DELETE FROM {table}")
        db_conn.commit()

    clean()
    yield {"cat": one("SELECT id FROM categories WHERE name = 'משכורת'"),
           "expense": one("SELECT id FROM categories WHERE name = 'רכב'"),
           "user": one("SELECT id FROM users WHERE name = 'Yosef'")}
    clean()


def add(client, ids, start, **extra):
    data = {"date": start.isoformat(), "amount": "10000", "category_id": ids["cat"], "user_id": ids["user"],
            "frequency": "monthly", "notes": "משכורת קונטל", "skip_existing": "1", **extra}
    r = client.post("/income", data=data, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def rows(db_conn):
    return db_conn.execute("SELECT * FROM transactions ORDER BY date").fetchall()


def rule(db_conn):
    return db_conn.execute("SELECT * FROM recurrences").fetchone()


def test_past_start_books_every_month_as_income(app_client, db_conn, ids):
    assert "added=6&skipped=0" in add(app_client, ids, months_ago(5))
    booked = rows(db_conn)
    assert [r["date"] for r in booked] == [months_ago(n).isoformat() for n in range(5, -1, -1)]
    assert {r["amount"] for r in booked} == {10000}
    assert rule(db_conn)["next_charge_date"] == months_ago(-1).isoformat()
    recurrence.apply_recurring()
    assert len(rows(db_conn)) == 6

    page = app_client.get("/finances/income").text
    assert page.count("משכורת קונטל") >= 7
    # Not an expense anywhere
    for url in ("/finances/recurrences", "/finances/recurrences/active", "/finances/statistics", "/finances"):
        r = app_client.get(url)
        assert r.status_code == 200
        if url != "/finances":  # the dashboard lists it among the latest rows
            assert "משכורת קונטל" not in r.text, url


def test_end_of_month_day_is_kept(app_client):
    dates, following = fi.due_dates(date(2025, 1, 31), "monthly", date(2025, 4, 1))
    assert dates == [date(2025, 1, 31), date(2025, 2, 28), date(2025, 3, 31)]
    assert following == date(2025, 4, 30)


def test_months_already_typed_in_are_skipped(app_client, db_conn, ids):
    app_client.post("/income", data={"date": months_ago(2, 9).isoformat(), "amount": "9500",
                                     "category_id": ids["cat"], "user_id": ids["user"]})
    preview = app_client.get("/api/recurrences/income-preview", params={
        "start": months_ago(3).isoformat(), "frequency": "monthly", "category_id": ids["cat"],
        "user_id": ids["user"]}).json()
    assert (preview["count"], preview["existing"]) == (4, 1)
    assert "added=3&skipped=1" in add(app_client, ids, months_ago(3))
    recurrence.apply_recurring()
    assert len(rows(db_conn)) == 4


def test_skipping_can_be_turned_off(app_client, db_conn, ids):
    app_client.post("/income", data={"date": months_ago(1).isoformat(), "amount": "500",
                                     "category_id": ids["cat"], "user_id": ids["user"]})
    assert "added=2&skipped=0" in add(app_client, ids, months_ago(1), skip_existing="")
    assert len(rows(db_conn)) == 3


def test_future_start_books_nothing_yet(app_client, db_conn, ids):
    assert "added=0" in add(app_client, ids, months_ago(-1))
    assert rows(db_conn) == []


@pytest.mark.parametrize("bad", [{"date": ""}, {"date": "0202-01-01"}, {"amount": "0"}, {"amount": "nan"},
                                 {"frequency": "hourly"}, {"category_id": "expense"}])
def test_bad_input_saves_nothing(app_client, db_conn, ids, bad):
    if "category_id" in bad:
        bad = {"category_id": ids["expense"]}
    assert "error=1" in add(app_client, ids, months_ago(1), **bad)
    assert rule(db_conn) is None


def test_raise_from_a_past_date_keeps_corrected_rows(app_client, db_conn, ids):
    add(app_client, ids, months_ago(4))
    bonus = rows(db_conn)[3]["id"]
    r = app_client.post(f"/income/{bonus}/edit-inline", data={
        "date": rows(db_conn)[3]["date"], "amount": "15000", "category_id": ids["cat"], "user_id": ids["user"]})
    assert r.status_code == 200 and "15000" in r.text

    rec_id = rule(db_conn)["id"]
    r = app_client.post(f"/income/fixed/{rec_id}/amount",
                        data={"amount": "12000", "since": months_ago(2).isoformat()}, follow_redirects=False)
    assert "changed=2" in r.headers["location"]
    assert [x["amount"] for x in rows(db_conn)] == [10000, 10000, 12000, 15000, 12000]
    assert rule(db_conn)["amount"] == 12000

    r = app_client.post(f"/income/fixed/{rec_id}/amount",
                        data={"amount": "1", "since": months_ago(-3).isoformat()}, follow_redirects=False)
    assert "error=1" in r.headers["location"]


def test_deleted_month_does_not_come_back(app_client, db_conn, ids):
    add(app_client, ids, months_ago(2))
    assert app_client.post(f"/income/{rows(db_conn)[1]['id']}/delete-inline").status_code == 200
    db_conn.execute("UPDATE recurrences SET next_charge_date = ?", (months_ago(2).isoformat(),))
    db_conn.commit()
    recurrence.apply_recurring()
    assert len(rows(db_conn)) == 2


def test_stop_resume_delete(app_client, db_conn, ids):
    add(app_client, ids, months_ago(2))
    rec_id = rule(db_conn)["id"]
    app_client.post(f"/income/fixed/{rec_id}/stop")
    assert not rule(db_conn)["active"]
    # Stopped a while ago: resuming does not fill the gap
    db_conn.execute("DELETE FROM transactions WHERE date > ?", (months_ago(2).isoformat(),))
    db_conn.execute("UPDATE recurrences SET next_charge_date = ?", (months_ago(1).isoformat(),))
    db_conn.commit()
    app_client.post(f"/income/fixed/{rec_id}/resume")
    assert rule(db_conn)["active"]
    assert months_ago(1).isoformat() not in [r["date"] for r in rows(db_conn)]

    app_client.post(f"/income/fixed/{rec_id}/delete")
    assert rule(db_conn) is None and rows(db_conn) == []
    assert app_client.post(f"/income/fixed/{rec_id}/delete").status_code == 404


def test_recurring_expense_is_still_negative(app_client, db_conn, ids):
    r = app_client.post("/api/recurrences", json={
        "name": "ביטוח", "amount": 300, "category_id": ids["expense"], "user_id": ids["user"],
        "frequency": "monthly", "day_of_month": 1, "next_charge_date": months_ago(1).isoformat()})
    assert r.status_code == 200
    assert [(x["amount"], x["notes"]) for x in rows(db_conn)] == [(-300, None)] * 2
    rec_id = rule(db_conn)["id"]
    assert app_client.post(f"/income/fixed/{rec_id}/delete").status_code == 404
