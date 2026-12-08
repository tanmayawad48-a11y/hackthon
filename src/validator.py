"""CSV schema validation and sanitization before inventory persistence."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = [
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

STRING_LIMITS = {"sku_id": 32, "product_name": 120, "category": 60}
INTEGER_COLUMNS = [
    "current_stock",
    "units_sold_90d",
    "lead_time_days",
    "days_since_last_sale",
    "days_to_expiry",
]
NON_NEGATIVE_COLUMNS = [
    "unit_cost",
    "selling_price",
    "current_stock",
    "units_sold_90d",
    "daily_sales_std",
    "lead_time_days",
    "days_since_last_sale",
    "days_to_expiry",
]
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def _clean_text(value: object, max_length: int) -> str:
    """Strip control characters and surrounding whitespace from CSV text."""
    text = "" if pd.isna(value) else str(value)
    return _CONTROL_CHARACTERS.sub("", text).strip()[:max_length]


def validate_inventory_csv(
    dataframe: pd.DataFrame,
) -> tuple[bool, list[str], pd.DataFrame]:
    """Validate required fields, types, ranges, duplicate IDs, and text fields.

    Returns a boolean, human-readable errors, and a cleaned dataframe in the
    database schema's required column order. Blank expiry values are allowed.
    """
    if not isinstance(dataframe, pd.DataFrame):
        return False, ["The uploaded file could not be read as a table."], pd.DataFrame()
    if dataframe.empty:
        return False, ["The CSV contains no inventory rows."], pd.DataFrame()

    missing = [column for column in REQUIRED_COLUMNS if column not in dataframe.columns]
    if missing:
        return (
            False,
            [f"Missing required columns: {', '.join(missing)}."],
            pd.DataFrame(columns=REQUIRED_COLUMNS),
        )

    cleaned = dataframe.loc[:, REQUIRED_COLUMNS].copy()
    errors: list[str] = []

    for column, max_length in STRING_LIMITS.items():
        cleaned[column] = cleaned[column].map(lambda value: _clean_text(value, max_length))
        blank_rows = cleaned.index[cleaned[column].eq("")].tolist()
        if blank_rows:
            row_numbers = ", ".join(str(index + 2) for index in blank_rows[:5])
            label = "SKU IDs" if column == "sku_id" else column.replace("_", " ").title()
            errors.append(f"{label} cannot be empty (CSV row(s): {row_numbers}).")

    duplicate_ids = cleaned.loc[
        cleaned["sku_id"].duplicated(keep=False), "sku_id"
    ].drop_duplicates()
    if not duplicate_ids.empty:
        examples = ", ".join(duplicate_ids.astype(str).tolist()[:5])
        errors.append(f"Duplicate SKU IDs found: {examples}.")

    for column in NON_NEGATIVE_COLUMNS:
        original = cleaned[column]
        converted = pd.to_numeric(original, errors="coerce")
        blank_expiry = (column == "days_to_expiry") & (
            original.isna() | original.astype(str).str.strip().eq("")
        )
        finite_values = pd.Series(
            np.isfinite(converted.to_numpy(dtype=float, na_value=np.nan)),
            index=cleaned.index,
        )
        non_finite = converted.notna() & ~finite_values
        if non_finite.any():
            errors.append(
                f"{column.replace('_', ' ').title()} must be a finite number."
            )
        invalid_type = (converted.isna() & ~blank_expiry) | non_finite
        if invalid_type.any():
            row_numbers = ", ".join(
                str(index + 2) for index in cleaned.index[invalid_type][:5]
            )
            errors.append(
                f"{column.replace('_', ' ').title()} must be numeric "
                f"(CSV row(s): {row_numbers})."
            )
        converted = converted.mask(non_finite)
        negative = converted < 0
        if negative.any():
            row_numbers = ", ".join(
                str(index + 2) for index in cleaned.index[negative][:5]
            )
            errors.append(
                f"{column.replace('_', ' ').title()} cannot be negative "
                f"(CSV row(s): {row_numbers})."
            )
        if column in INTEGER_COLUMNS:
            fractional = converted.notna() & (converted % 1 != 0)
            if fractional.any():
                row_numbers = ", ".join(
                    str(index + 2) for index in cleaned.index[fractional][:5]
                )
                errors.append(
                    f"{column.replace('_', ' ').title()} must be a whole number "
                    f"(CSV row(s): {row_numbers})."
                )
            cleaned[column] = (
                converted.astype("Int64") if not fractional.any() else converted
            )
        else:
            cleaned[column] = converted.astype(float)

    return not errors, errors, cleaned

