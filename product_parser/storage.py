"""Store parsed variants in SQLite and record every price change."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .parser import Product

SCHEMA = """
CREATE TABLE IF NOT EXISTS variants (
    product_id TEXT, shade TEXT, name TEXT, sku TEXT,
    old_price REAL, price REAL, discount_pct INTEGER, updated_at TEXT,
    PRIMARY KEY (product_id, shade)
);
CREATE TABLE IF NOT EXISTS price_history (
    id INTEGER PRIMARY KEY, product_id TEXT, shade TEXT,
    old_price REAL, price REAL, seen_at TEXT
);
"""


def connect(path: str = "prices.db") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def save(conn: sqlite3.Connection, product: Product) -> int:
    """Save a product and return how many of its variants are new or changed price."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    changed = 0
    for v in product.variants:
        if v.price is None:
            continue
        key = (product.product_id, v.shade)
        previous = conn.execute(
            "SELECT old_price, price FROM variants WHERE product_id=? AND shade=?", key
        ).fetchone()
        if previous != (v.old_price, v.price):
            conn.execute(
                "INSERT INTO price_history (product_id, shade, old_price, price, seen_at) "
                "VALUES (?,?,?,?,?)",
                (*key, v.old_price, v.price, now),
            )
            changed += 1
        conn.execute(
            "INSERT OR REPLACE INTO variants VALUES (?,?,?,?,?,?,?,?)",
            (*key, product.name, v.sku_code, v.old_price, v.price, v.discount_pct, now),
        )
    conn.commit()
    return changed


def export_excel(conn: sqlite3.Connection, path: str) -> int:
    """Write the current prices to an Excel file and return the row count."""
    from openpyxl import Workbook

    rows = conn.execute(
        "SELECT product_id, name, shade, sku, old_price, price, discount_pct "
        "FROM variants ORDER BY name, shade"
    ).fetchall()
    book = Workbook()
    sheet = book.active
    sheet.title = "Prices"
    sheet.append(
        ["Product ID", "Name", "Shade", "Code", "Old price", "Price", "Discount %"]
    )
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    book.save(path)
    return len(rows)
