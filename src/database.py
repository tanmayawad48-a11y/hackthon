"""SQLite persistence and deterministic sample-data seeding for StockSense."""

from __future__ import annotations

import csv
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Mapping

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "stocksense.db"
SAMPLE_CSV_PATH = DATA_DIR / "sample_msme_data.csv"

INVENTORY_COLUMNS = [
    "sku_id",
    "product_name",
    "category",
    "unit_cost",
    "selling_price",
    "current_stock",
    "units_sold_90d",
    "daily_sales_std",
    "lead_time_days",
    "days_since_last_sale",
    "days_to_expiry",
]

CREATE_INVENTORY_TABLE = """
CREATE TABLE IF NOT EXISTS inventory (
    sku_id TEXT PRIMARY KEY,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_cost REAL NOT NULL CHECK (unit_cost >= 0),
    selling_price REAL NOT NULL CHECK (selling_price >= 0),
    current_stock INTEGER NOT NULL CHECK (current_stock >= 0),
    units_sold_90d INTEGER NOT NULL CHECK (units_sold_90d >= 0),
    daily_sales_std REAL NOT NULL CHECK (daily_sales_std >= 0),
    lead_time_days INTEGER NOT NULL CHECK (lead_time_days >= 0),
    days_since_last_sale INTEGER NOT NULL CHECK (days_since_last_sale >= 0),
    days_to_expiry INTEGER CHECK (days_to_expiry >= 0),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_ACTION_LOGS_TABLE = """
CREATE TABLE IF NOT EXISTS action_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku_id TEXT NOT NULL,
    action_type TEXT NOT NULL CHECK (action_type IN ('RESTOCK', 'CLEARANCE')),
    quantity INTEGER,
    discount_rate REAL,
    details TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (sku_id) REFERENCES inventory (sku_id) ON DELETE CASCADE
)
"""

INSERT_INVENTORY_SQL = """
INSERT INTO inventory (
    sku_id, product_name, category, unit_cost, selling_price, current_stock,
    units_sold_90d, daily_sales_std, lead_time_days, days_since_last_sale,
    days_to_expiry
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

UPSERT_INVENTORY_SQL = """
INSERT INTO inventory (
    sku_id, product_name, category, unit_cost, selling_price, current_stock,
    units_sold_90d, daily_sales_std, lead_time_days, days_since_last_sale,
    days_to_expiry
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (sku_id) DO UPDATE SET
    product_name = excluded.product_name,
    category = excluded.category,
    unit_cost = excluded.unit_cost,
    selling_price = excluded.selling_price,
    current_stock = excluded.current_stock,
    units_sold_90d = excluded.units_sold_90d,
    daily_sales_std = excluded.daily_sales_std,
    lead_time_days = excluded.lead_time_days,
    days_since_last_sale = excluded.days_since_last_sale,
    days_to_expiry = excluded.days_to_expiry,
    updated_at = CURRENT_TIMESTAMP
"""


@contextmanager
def get_connection(db_path: str | Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection and commit or roll back atomically."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _read_sample_records() -> list[dict[str, object]]:
    """Load the checked-in 50-SKU synthetic dataset used by the local app."""
    with SAMPLE_CSV_PATH.open("r", newline="", encoding="utf-8") as sample_file:
        records: list[dict[str, object]] = []
        for row in csv.DictReader(sample_file):
            record: dict[str, object] = dict(row)
            for column in (
                "unit_cost",
                "selling_price",
                "daily_sales_std",
            ):
                record[column] = float(str(row[column]))
            for column in (
                "current_stock",
                "units_sold_90d",
                "lead_time_days",
                "days_since_last_sale",
                "days_to_expiry",
            ):
                raw_value = row[column]
                record[column] = int(raw_value) if raw_value else None
            records.append(record)
    return records


def _record_values(record: Mapping[str, object]) -> tuple[object, ...]:
    """Return inventory values in the database schema's stable column order."""
    return tuple(_normalize_db_value(record[column]) for column in INVENTORY_COLUMNS)


def _normalize_db_value(value: object) -> object:
    """Convert pandas/NumPy scalars and missing values to SQLite-safe values."""
    if pd.isna(value):
        return None
    return value.item() if hasattr(value, "item") else value


def _seed_if_empty(connection: sqlite3.Connection) -> int:
    """Insert the sample catalog only when the inventory table has no rows."""
    current_count = connection.execute(
        "SELECT COUNT(*) AS row_count FROM inventory"
    ).fetchone()["row_count"]
    if current_count:
        return int(current_count)

    records = _read_sample_records()
    connection.executemany(
        INSERT_INVENTORY_SQL,
        [_record_values(record) for record in records],
    )
    return len(records)


def initialize_database(db_path: str | Path = DB_PATH) -> None:
    """Create the schema and seed the default catalog when it is empty."""
    with get_connection(db_path) as connection:
        connection.execute(CREATE_INVENTORY_TABLE)
        connection.execute(CREATE_ACTION_LOGS_TABLE)
        _seed_if_empty(connection)


def get_inventory(db_path: str | Path = DB_PATH) -> pd.DataFrame:
    """Read the complete inventory catalog in a predictable display order."""
    with get_connection(db_path) as connection:
        return pd.read_sql_query(
            "SELECT sku_id, product_name, category, unit_cost, selling_price, "
            "current_stock, units_sold_90d, daily_sales_std, lead_time_days, "
            "days_since_last_sale, days_to_expiry "
            "FROM inventory ORDER BY sku_id",
            connection,
        )


def import_inventory_records(
    records: pd.DataFrame, db_path: str | Path = DB_PATH
) -> int:
    """Insert or update validated inventory rows using bound SQL parameters."""
    values: list[tuple[object, ...]] = []
    for record in records[INVENTORY_COLUMNS].itertuples(index=False, name=None):
        values.append(tuple(_normalize_db_value(value) for value in record))
    with get_connection(db_path) as connection:
        connection.executemany(UPSERT_INVENTORY_SQL, values)
    return len(values)


def add_inventory_item(
    item: Mapping[str, object], db_path: str | Path = DB_PATH
) -> None:
    """Add one validated SKU; duplicate identifiers raise IntegrityError."""
    with get_connection(db_path) as connection:
        connection.execute(INSERT_INVENTORY_SQL, _record_values(item))


def apply_restock(
    sku_id: str, quantity: int, db_path: str | Path = DB_PATH
) -> bool:
    """Increase on-hand stock and append a restock audit record atomically."""
    if quantity <= 0:
        raise ValueError("Restock quantity must be greater than zero.")
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            "UPDATE inventory SET current_stock = current_stock + ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE sku_id = ?",
            (quantity, sku_id),
        )
        if cursor.rowcount == 0:
            return False
        connection.execute(
            "INSERT INTO action_logs "
            "(sku_id, action_type, quantity, discount_rate, details) "
            "VALUES (?, ?, ?, ?, ?)",
            (sku_id, "RESTOCK", quantity, None, f"Received {quantity} units."),
        )
    return True


def apply_clearance(
    sku_id: str, discount_rate: float, db_path: str | Path = DB_PATH
) -> bool:
    """Record an approved clearance discount in the action history."""
    if not 0 <= discount_rate <= 1:
        raise ValueError("Clearance discount must be between 0 and 1.")
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT current_stock FROM inventory WHERE sku_id = ?", (sku_id,)
        ).fetchone()
        if row is None:
            return False
        connection.execute(
            "INSERT INTO action_logs "
            "(sku_id, action_type, quantity, discount_rate, details) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                sku_id,
                "CLEARANCE",
                int(row["current_stock"]),
                discount_rate,
                f"Clearance recorded at {discount_rate:.0%} off.",
            ),
        )
    return True


def get_recent_action_logs(
    limit: int = 50, db_path: str | Path = DB_PATH
) -> pd.DataFrame:
    """Read the newest persisted actions, binding the requested row limit."""
    safe_limit = max(1, min(int(limit), 500))
    with get_connection(db_path) as connection:
        return pd.read_sql_query(
            "SELECT log_id, sku_id, action_type, quantity, discount_rate, details, "
            "created_at FROM action_logs ORDER BY log_id DESC LIMIT ?",
            connection,
            params=(safe_limit,),
        )


def reset_to_default_inventory(db_path: str | Path = DB_PATH) -> int:
    """Clear user actions and restore the checked-in 50-SKU sample catalog."""
    with get_connection(db_path) as connection:
        connection.execute("DELETE FROM action_logs")
        connection.execute("DELETE FROM inventory")
        return _seed_if_empty(connection)

