"""SQLite storage for extracted receipts.

Chosen over CSV/JSON because both the dashboard (GROUP BY aggregations) and the
"chat with your data" feature (text-to-SQL) are naturally SQL problems, and a
single-file DB needs zero setup. If this ever goes multi-user, the same schema
moves to Postgres unchanged.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import pandas as pd

from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS receipts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type     TEXT NOT NULL,          -- 'email' | 'image' | 'pdf'
    source_id       TEXT UNIQUE,            -- gmail message id or filename (dedupe key)
    merchant        TEXT,
    txn_date        TEXT,                   -- ISO 'YYYY-MM-DD'
    amount          REAL,
    currency        TEXT,
    category        TEXT,
    invoice_number  TEXT,
    additional_info TEXT,
    raw_excerpt     TEXT,                   -- short source snippet, for auditing
    ingested_at     TEXT
);
"""


@contextmanager
def connect():
    """Yield a connection with row access by column name."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def already_ingested(source_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM receipts WHERE source_id = ?", (source_id,)
        ).fetchone()
        return row is not None


def insert_receipt(record: dict) -> bool:
    """Insert one receipt. Returns False if it was a duplicate source_id."""
    record.setdefault("ingested_at", datetime.now(timezone.utc).isoformat())
    cols = [
        "source_type", "source_id", "merchant", "txn_date", "amount",
        "currency", "category", "invoice_number", "additional_info",
        "raw_excerpt", "ingested_at",
    ]
    values = [record.get(c) for c in cols]
    placeholders = ", ".join("?" for _ in cols)
    with connect() as conn:
        try:
            conn.execute(
                f"INSERT INTO receipts ({', '.join(cols)}) VALUES ({placeholders})",
                values,
            )
            return True
        except sqlite3.IntegrityError:
            return False  # duplicate source_id


def load_receipts() -> pd.DataFrame:
    """Return all receipts as a DataFrame (empty with correct columns if none)."""
    with connect() as conn:
        df = pd.read_sql_query("SELECT * FROM receipts ORDER BY txn_date DESC", conn)
    if not df.empty:
        df["txn_date"] = pd.to_datetime(df["txn_date"], errors="coerce")
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    return df


def run_select(sql: str) -> pd.DataFrame:
    """Execute a read-only SELECT for the chatbot. Raises on anything else."""
    stripped = sql.strip().rstrip(";").strip()
    lowered = stripped.lower()
    if not lowered.startswith(("select", "with")):
        raise ValueError("Only SELECT queries are permitted.")
    # Block stacked/mutating statements defensively.
    forbidden = (";", " insert ", " update ", " delete ", " drop ",
                 " alter ", " create ", " attach ", " pragma ")
    if any(tok in f" {lowered} " for tok in forbidden):
        raise ValueError("Query contains a forbidden statement.")
    with connect() as conn:
        return pd.read_sql_query(stripped, conn)


if __name__ == "__main__":
    init_db()
    print(f"Initialized database at {DB_PATH}")
