"""The personal link of the iPhone expense shortcut (בלי לפתוח).

The token is derived, never stored: the session secret signs ``{"u": USERNAME, "v": version}``.
Only the version lives in `system_settings` (`shortcut_link_version:<USERNAME>`, absent = 1),
so rotating the link is one write and every older link stops working at once.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from itsdangerous import BadSignature, URLSafeSerializer

from .access import USER_KARINA, USER_YOSEF, normalise_username
from .auth_middleware import _secret_key
from .people import find_person, household

SALT = "shortcut-link"
SHORTCUT_USERS = frozenset({USER_YOSEF, USER_KARINA})


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(_secret_key(), salt=SALT)


def _version_key(username: str) -> str:
    return f"shortcut_link_version:{username}"


def current_version(conn: sqlite3.Connection, user: Any) -> int:
    row = conn.execute(
        "SELECT value FROM system_settings WHERE key = ?", (_version_key(normalise_username(user)),)
    ).fetchone()
    try:
        return max(int(row["value"]), 1) if row else 1
    except (TypeError, ValueError):
        return 1


def _set_version(conn: sqlite3.Connection, username: str, version: int) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
        (_version_key(username), str(version)),
    )
    conn.commit()


def can_use(user: Any) -> bool:
    """Only the household gets a shortcut link (the module-only logins never add expenses)."""
    return normalise_username(user) in SHORTCUT_USERS


def make_token(conn: sqlite3.Connection, user: Any) -> str:
    username = normalise_username(user)
    return _serializer().dumps({"u": username, "v": current_version(conn, username)})


def user_from_token(conn: sqlite3.Connection, token: str) -> dict | None:
    """The household person (as `people.household` gives them) a valid current token belongs to, else None."""
    try:
        data = _serializer().loads(token or "")
    except (BadSignature, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    username = normalise_username(data.get("u"))
    if username not in SHORTCUT_USERS:
        return None
    version = data.get("v")
    if not isinstance(version, int) or isinstance(version, bool) or version != current_version(conn, username):
        return None
    return find_person(household(conn), username)


def rotate(conn: sqlite3.Connection, user: Any) -> tuple[str, int]:
    """Move to the next version: the old links stop working. Returns (token, version)."""
    username = normalise_username(user)
    version = current_version(conn, username) + 1
    _set_version(conn, username, version)
    return make_token(conn, username), version


def restore(conn: sqlite3.Connection, user: Any, version: int) -> tuple[str, int]:
    """Undo the last rotation: only `current - 1` is accepted (ValueError otherwise)."""
    username = normalise_username(user)
    current = current_version(conn, username)
    if version != current - 1 or version < 1:
        raise ValueError("only the previous version can be restored")
    _set_version(conn, username, version)
    return make_token(conn, username), version
