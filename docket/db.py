"""Storage. Everything that lists or totals invoices reads the `invoices` and `line_items`
views. The `invoices` view is the one place that leaves out deleted invoices."""

import math
import os
import shutil
import sqlite3
import time
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS stored_invoice (
  id INTEGER PRIMARY KEY, supplier TEXT, number TEXT, date TEXT, gst_cents INTEGER, total_cents INTEGER,
  adds_up INTEGER NOT NULL DEFAULT 0, pages INTEGER NOT NULL DEFAULT 0, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS stored_line_item (
  id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES stored_invoice(id),
  description TEXT, quantity REAL, unit_price_cents INTEGER, amount_cents INTEGER);
CREATE INDEX IF NOT EXISTS line_item_invoice ON stored_line_item(invoice_id);
CREATE VIEW IF NOT EXISTS invoices AS
  SELECT id, supplier, number, date, gst_cents, total_cents, adds_up, pages
  FROM stored_invoice WHERE deleted_at IS NULL;
CREATE VIEW IF NOT EXISTS line_items AS
  SELECT i.id, i.invoice_id, v.date, v.supplier, v.number AS invoice_number,
    i.description, i.quantity, i.unit_price_cents, i.amount_cents
  FROM stored_line_item i JOIN invoices v ON v.id = i.invoice_id;
"""

# What a question's query sees. These are the same two views, with money in dollars so that no query has to convert it.
QUESTION_VIEWS = """
CREATE TEMP VIEW invoices AS SELECT id, supplier, number, date,
  gst_cents / 100.0 AS gst, total_cents / 100.0 AS total FROM main.invoices;
CREATE TEMP VIEW line_items AS SELECT invoice_id, date, supplier, invoice_number, description, quantity,
  unit_price_cents / 100.0 AS unit_price, amount_cents / 100.0 AS amount FROM main.line_items;
"""
MAX_LINE_ITEMS = 300  # on one invoice
MAX_ROWS = 200
MAX_SECONDS = 2


def data_dir() -> Path:
    return Path(os.environ.get("DOCKET_DATA") or Path(__file__).parent.parent / "data").resolve()


@contextmanager
def connect():
    """One transaction. It is saved in full, or not at all."""
    data_dir().mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data_dir() / "docket.db", isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    finally:
        conn.close()  # closing without COMMIT rolls back


def norm(text: str | None) -> str:
    return " ".join((text or "").casefold().split())


def cents(dollars: Decimal | None) -> int | None:
    return None if dollars is None else int((dollars * 100).quantize(Decimal(1), ROUND_HALF_UP))


def line_amount(quantity: float | None, unit_price_cents: int | None) -> int | None:
    if quantity is None or unit_price_cents is None:
        return None
    return int((Decimal(str(quantity)) * unit_price_cents).quantize(Decimal(1), ROUND_HALF_UP))


def list_invoices(conn) -> list[dict]:
    # An invoice with no date comes first, so that the owner notices it.
    rows = conn.execute("SELECT * FROM invoices ORDER BY date IS NULL DESC, date DESC, id DESC")
    found = {r["id"]: {**dict(r), "adds_up": bool(r["adds_up"]), "items": []} for r in rows}
    for r in conn.execute(
        "SELECT id, invoice_id, description, quantity, unit_price_cents, amount_cents FROM line_items ORDER BY id"
    ):
        found[r["invoice_id"]]["items"].append(dict(r))
    return list(found.values())


def is_duplicate(conn, reading) -> bool:
    # shortcut: compares with every saved invoice, store the normalised names if the sheet passes a few thousand
    for saved in conn.execute("SELECT * FROM invoices ORDER BY id"):
        if norm(saved["supplier"]) != norm(reading.supplier):
            continue
        if norm(saved["number"]) and norm(reading.number):
            same = norm(saved["number"]) == norm(reading.number)
        else:
            same = (
                reading.date is not None
                and reading.total is not None
                and (saved["date"], saved["total_cents"]) == (reading.date.isoformat(), cents(reading.total))
            )
        if same:
            return True
    return False


def check_sums(conn, invoice_id: int) -> None:
    invoice = conn.execute("SELECT * FROM stored_invoice WHERE id = ?", (invoice_id,)).fetchone()
    items = conn.execute(
        "SELECT coalesce(sum(amount_cents), 0) FROM stored_line_item WHERE invoice_id = ?", (invoice_id,)
    ).fetchone()[0]
    total, gst = invoice["total_cents"], invoice["gst_cents"] or 0
    ok = total is not None and min(abs(items - total), abs(items - (total - gst))) <= 5
    conn.execute("UPDATE stored_invoice SET adds_up = ? WHERE id = ?", (ok, invoice_id))


def photo_folder(invoice_id: int) -> Path:
    return data_dir() / "photos" / str(invoice_id)


def add_line_item(conn, invoice_id: int, description=None, quantity=None, unit_price_cents=None, amount_cents=None) -> int:
    """Save a line item at the bottom of its invoice."""
    # An id is never used twice, or a page that still shows a deleted line item could change a newer one.
    last = conn.execute("SELECT coalesce(max(id), 0) FROM stored_line_item").fetchone()[0]
    item_id = max(last, conn.execute("PRAGMA user_version").fetchone()[0]) + 1
    conn.execute(
        "INSERT INTO stored_line_item (id, invoice_id, description, quantity, unit_price_cents, amount_cents)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, invoice_id, description, quantity, unit_price_cents, amount_cents),
    )
    return item_id


def delete_line_item(conn, item_id: int) -> None:
    conn.execute("DELETE FROM stored_line_item WHERE id = ?", (item_id,))
    # SQLite keeps this number in the database file for the app to use. Here it is the highest deleted id.
    highest = max(item_id, conn.execute("PRAGMA user_version").fetchone()[0])
    conn.execute(f"PRAGMA user_version = {highest:d}")


def add_invoice(conn, reading, photos: list[tuple[str, bytes]] = ()) -> int:
    """Save a reading with its photos, given in page order as (file extension, bytes)."""
    date = reading.date and reading.date.isoformat()
    invoice_id = conn.execute(
        "INSERT INTO stored_invoice (supplier, number, date, gst_cents, total_cents, pages) VALUES (?, ?, ?, ?, ?, ?)",
        (reading.supplier, reading.number, date, cents(reading.gst), cents(reading.total), len(photos)),
    ).lastrowid
    for i in reading.line_items:
        quantity = None if i.quantity is None else float(i.quantity)
        add_line_item(conn, invoice_id, i.description, quantity, cents(i.unit_price), cents(i.amount))
    check_sums(conn, invoice_id)
    if photos:
        folder = photo_folder(invoice_id)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for page, (extension, content) in enumerate(photos, 1):
                (folder / f"{page}.{extension}").write_bytes(content)
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return invoice_id


def run_query(sql: str) -> dict:
    """Run one query written by the AI model. It can read the two views and nothing else."""
    if "stored_" in sql.lower():  # the tables behind the views still hold deleted invoices
        raise sqlite3.DatabaseError("Only the invoices and line_items views can be read.")
    with connect():
        pass  # makes sure the database exists
    conn = sqlite3.connect(f"{(data_dir() / 'docket.db').as_uri()}?mode=ro", uri=True, isolation_level=None)
    try:
        conn.executescript(QUESTION_VIEWS)
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

        def authorize(action, table, *_):
            hidden = (table or "").startswith("sqlite_")  # SQLite's own tables describe the stored ones
            return sqlite3.SQLITE_OK if action in allowed and not hidden else sqlite3.SQLITE_DENY

        conn.set_authorizer(authorize)
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        deadline = time.monotonic() + MAX_SECONDS
        conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        cursor = conn.execute(sql)  # refuses more than one statement
        if cursor.description is None:
            raise sqlite3.DatabaseError("That isn't a query.")
        rows = cursor.fetchmany(MAX_ROWS + 1)
        if any(isinstance(v, bytes) or v in (math.inf, -math.inf) for r in rows for v in r):
            raise sqlite3.DatabaseError("The result can't be shown.")
        return {
            "columns": [c[0] for c in cursor.description],
            "rows": [[round(v, 2) if isinstance(v, float) else v for v in r] for r in rows[:MAX_ROWS]],
            "more": len(rows) > MAX_ROWS,
        }
    finally:
        conn.close()
