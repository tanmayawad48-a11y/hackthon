"""Unit tests for uploaded CSV validation and sanitization."""

import pandas as pd

from src.validator import REQUIRED_COLUMNS, validate_inventory_csv


def _valid_csv_row(**overrides: object) -> pd.DataFrame:
    row: dict[str, object] = {
        "sku_id": "SKU-9001",
        "product_name": "Sample item",
        "category": "FMCG",
        "unit_cost": 10.0,
        "selling_price": 15.0,
        "current_stock": 20,
        "units_sold_90d": 60,
        "daily_sales_std": 1.2,
        "lead_time_days": 4,
        "days_since_last_sale": 1,
        "days_to_expiry": 999,
    }
    row.update(overrides)
    return pd.DataFrame([row])


def test_validator_rejects_missing_required_columns() -> None:
    dataframe = _valid_csv_row().drop(columns=["selling_price"])
    is_valid, errors, cleaned = validate_inventory_csv(dataframe)
    assert not is_valid
    assert any("selling_price" in error for error in errors)
    assert list(cleaned.columns) == REQUIRED_COLUMNS


def test_validator_rejects_negative_prices() -> None:
    is_valid, errors, _ = validate_inventory_csv(_valid_csv_row(selling_price=-1))
    assert not is_valid
    assert any("Selling Price cannot be negative" in error for error in errors)


def test_validator_rejects_negative_stock() -> None:
    is_valid, errors, _ = validate_inventory_csv(_valid_csv_row(current_stock=-2))
    assert not is_valid
    assert any("Current Stock cannot be negative" in error for error in errors)


def test_validator_rejects_malformed_numeric_types() -> None:
    is_valid, errors, _ = validate_inventory_csv(_valid_csv_row(units_sold_90d="many"))
    assert not is_valid
    assert any("Units Sold 90D must be numeric" in error for error in errors)


def test_validator_rejects_infinite_numeric_values() -> None:
    is_valid, errors, _ = validate_inventory_csv(_valid_csv_row(unit_cost=float("inf")))
    assert not is_valid
    assert any("Unit Cost must be a finite number" in error for error in errors)


def test_validator_rejects_fractional_integer_fields() -> None:
    is_valid, errors, _ = validate_inventory_csv(_valid_csv_row(current_stock=2.5))
    assert not is_valid
    assert any("Current Stock must be a whole number" in error for error in errors)


def test_validator_strips_whitespace_from_text_values() -> None:
    is_valid, errors, cleaned = validate_inventory_csv(
        _valid_csv_row(sku_id=" SKU-9001 ", product_name="  Sample item  ")
    )
    assert is_valid
    assert not errors
    assert cleaned.loc[0, "sku_id"] == "SKU-9001"
    assert cleaned.loc[0, "product_name"] == "Sample item"


def test_validator_rejects_empty_sku_id() -> None:
    is_valid, errors, _ = validate_inventory_csv(_valid_csv_row(sku_id="   "))
    assert not is_valid
    assert any("SKU IDs cannot be empty" in error for error in errors)


def test_validator_rejects_duplicate_sku_ids() -> None:
    dataframe = pd.concat([_valid_csv_row(), _valid_csv_row()], ignore_index=True)
    is_valid, errors, _ = validate_inventory_csv(dataframe)
    assert not is_valid
    assert any("Duplicate SKU IDs" in error for error in errors)


def test_validator_allows_blank_expiry_for_non_perishables() -> None:
    is_valid, errors, cleaned = validate_inventory_csv(
        _valid_csv_row(days_to_expiry=None)
    )
    assert is_valid
    assert not errors
    assert pd.isna(cleaned.loc[0, "days_to_expiry"])


def test_validator_returns_clean_required_column_order() -> None:
    dataframe = _valid_csv_row().assign(extra_note="ignored")
    is_valid, errors, cleaned = validate_inventory_csv(dataframe)
    assert is_valid
    assert not errors
    assert list(cleaned.columns) == REQUIRED_COLUMNS

