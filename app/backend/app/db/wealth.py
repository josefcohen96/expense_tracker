"""נטו (wealth) module schema: portfolio registry, the event-sourced ledger and the price cache.

Nothing derived is stored: values, returns, lots, tax liability and fees are
replayed from `wealth_transactions` on every request (services/wealth/).
"""

import sqlite3


def ensure_schema(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS wealth_portfolios (
            id              TEXT PRIMARY KEY,
            name            TEXT NOT NULL,
            portfolio_type  TEXT NOT NULL CHECK (portfolio_type IN ('REAL','PROVIDENT','SHADOW')),
            description     TEXT NOT NULL DEFAULT ''
        )
    """)

    # The single event-sourced ledger. Real, provident and shadow portfolios all write here.
    # quantity * price_native is the row's notional in `currency`;
    # fx_rate_usd_ils is the ILS price of one USD at the time of the event.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS wealth_transactions (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp        TEXT NOT NULL,
            portfolio_id     TEXT NOT NULL REFERENCES wealth_portfolios(id),
            portfolio_type   TEXT NOT NULL CHECK (portfolio_type IN ('REAL','PROVIDENT','SHADOW')),
            asset_ticker     TEXT NOT NULL,
            action           TEXT NOT NULL CHECK (action IN ('BUY','SELL','DEPOSIT','WITHDRAWAL','FEE','DIVIDEND')),
            quantity         REAL NOT NULL CHECK (quantity >= 0),
            price_native     REAL NOT NULL CHECK (price_native >= 0),
            currency         TEXT NOT NULL CHECK (currency IN ('USD','ILS')),
            fx_rate_usd_ils  REAL NOT NULL CHECK (fx_rate_usd_ils > 0),
            commission_ils   REAL NOT NULL DEFAULT 0 CHECK (commission_ils >= 0),
            tax_withheld_ils REAL NOT NULL DEFAULT 0 CHECK (tax_withheld_ils >= 0),
            basis_ils        REAL DEFAULT NULL
        )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_wealth_tx_portfolio_time "
        "ON wealth_transactions (portfolio_id, timestamp)"
    )

    # --- Migrations ---
    # basis_ils: tax cost of a BUY that is not what was paid (opening positions from an IBI statement).
    try:
        cols = [r[1] for r in cur.execute("PRAGMA table_info('wealth_transactions')").fetchall()]
        if "basis_ils" not in cols:
            cur.execute("ALTER TABLE wealth_transactions ADD COLUMN basis_ils REAL DEFAULT NULL")
    except Exception:
        pass  # Migration best-effort; do not fail app startup

    # Daily closes in the instrument's own currency: Yahoo cache, USDILS=X and implied fund NAVs.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS wealth_prices (
            ticker TEXT NOT NULL,
            date   TEXT NOT NULL,
            close  REAL NOT NULL,
            PRIMARY KEY (ticker, date)
        )
    """)
