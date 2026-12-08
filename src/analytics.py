"""Pure and explainable inventory analytics used by the StockSense dashboard."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

SERVICE_LEVEL_Z = 1.65
LOOKBACK_DAYS = 90
DEFAULT_STOCKOUT_RUNWAY = 999.0


def validate_stress_parameters(
    demand_surge_pct: float, supplier_delay_days: int
) -> None:
    """Raise ValueError when a what-if scenario exceeds supported slider bounds."""
    if not -30 <= demand_surge_pct <= 100:
        raise ValueError("Demand surge must be between -30% and +100%.")
    if not 0 <= supplier_delay_days <= 30:
        raise ValueError("Supplier delay must be between 0 and 30 days.")


def calculate_inventory_metrics(
    inventory: pd.DataFrame,
    demand_surge_pct: float = 0.0,
    supplier_delay_days: int = 0,
) -> pd.DataFrame:
    """Return per-SKU stock, replenishment, ABC, dead-stock, and cash metrics.

    The input is never modified. Demand and lead-time stress values affect only
    the returned calculations, so a what-if scenario does not change SQLite.
    """
    validate_stress_parameters(demand_surge_pct, supplier_delay_days)
    result = inventory.copy().reset_index(drop=True)
    if result.empty:
        for column in (
            "average_daily_sales",
            "effective_ads",
            "effective_lead_time",
            "safety_stock",
            "reorder_point",
            "recommended_order_qty",
            "estimated_order_cost",
            "days_until_stockout",
            "revenue_90d",
            "cumulative_revenue_share_pct",
            "abc_class",
            "is_dead_stock",
            "discount_rate",
            "inventory_value",
            "trapped_cash",
            "recoverable_cash",
            "order_now",
            "stockout_risk",
            "stock_status",
        ):
            result[column] = pd.Series(dtype="float64")
        return result

    sales = pd.to_numeric(result["units_sold_90d"], errors="raise").astype(float)
    stock = pd.to_numeric(result["current_stock"], errors="raise").astype(float)
    unit_cost = pd.to_numeric(result["unit_cost"], errors="raise").astype(float)
    selling_price = pd.to_numeric(result["selling_price"], errors="raise").astype(float)
    daily_std = pd.to_numeric(result["daily_sales_std"], errors="raise").astype(float)
    lead_time = pd.to_numeric(result["lead_time_days"], errors="raise").astype(float)
    idle_days = pd.to_numeric(result["days_since_last_sale"], errors="raise").astype(float)
    expiry_days = pd.to_numeric(result["days_to_expiry"], errors="coerce").fillna(999.0)

    result["average_daily_sales"] = sales / LOOKBACK_DAYS
    result["effective_ads"] = result["average_daily_sales"] * (
        1.0 + demand_surge_pct / 100.0
    )
    result["effective_lead_time"] = lead_time + supplier_delay_days
    result["safety_stock"] = (
        SERVICE_LEVEL_Z
        * daily_std
        * np.sqrt(result["effective_lead_time"].astype(float))
    )
    result["reorder_point"] = (
        result["effective_ads"] * result["effective_lead_time"]
        + result["safety_stock"]
    )

    target_stock = result["effective_ads"] * 30.0 + result["safety_stock"]
    result["recommended_order_qty"] = np.maximum(
        0, np.ceil(target_stock - stock)
    ).astype(int)
    result["estimated_order_cost"] = result["recommended_order_qty"] * unit_cost

    effective_ads = result["effective_ads"].to_numpy(dtype=float)
    result["days_until_stockout"] = np.divide(
        stock.to_numpy(dtype=float),
        effective_ads,
        out=np.full(len(result), DEFAULT_STOCKOUT_RUNWAY, dtype=float),
        where=effective_ads > 0,
    )
    result["revenue_90d"] = sales * selling_price

    total_revenue = float(result["revenue_90d"].sum())
    sorted_indices = result.sort_values(
        ["revenue_90d", "sku_id"], ascending=[False, True]
    ).index
    if total_revenue > 0:
        cumulative_share = (
            result.loc[sorted_indices, "revenue_90d"].cumsum() / total_revenue * 100.0
        )
    else:
        cumulative_share = pd.Series(100.0, index=sorted_indices)
    result["cumulative_revenue_share_pct"] = np.nan
    result.loc[sorted_indices, "cumulative_revenue_share_pct"] = cumulative_share
    result["abc_class"] = "C"
    result.loc[sorted_indices, "abc_class"] = np.select(
        [cumulative_share.to_numpy() <= 70.0, cumulative_share.to_numpy() <= 90.0],
        ["A", "B"],
        default="C",
    )

    is_dead_stock = (
        (idle_days >= 60)
        | (result["days_until_stockout"] > 180.0)
        | (expiry_days <= 45.0)
    )
    result["is_dead_stock"] = is_dead_stock.astype(bool)
    expiring_soon_or_idle_90 = (expiry_days <= 45.0) | (idle_days >= 90.0)
    idle_60_to_89 = (idle_days >= 60.0) & (idle_days < 90.0)
    overstocked = result["days_until_stockout"] > 180.0
    result["discount_rate"] = np.select(
        [expiring_soon_or_idle_90, idle_60_to_89, overstocked],
        [0.30, 0.20, 0.15],
        default=0.0,
    )

    result["inventory_value"] = stock * unit_cost
    result["trapped_cash"] = result["inventory_value"]
    result["recoverable_cash"] = (
        stock * selling_price * (1.0 - result["discount_rate"])
    )
    result["order_now"] = (
        (stock <= result["reorder_point"]) & ~result["is_dead_stock"]
    )
    result["stockout_risk"] = (
        (result["days_until_stockout"] < 14.0) & ~result["is_dead_stock"]
    )
    result["stock_status"] = np.select(
        [result["is_dead_stock"], result["stockout_risk"]],
        ["Dead Stock", "Stockout Risk"],
        default="Healthy",
    )
    return result


def summarize_category_abc(metrics: pd.DataFrame) -> pd.DataFrame:
    """Aggregate catalog value and clearance exposure by category and ABC class."""
    if metrics.empty:
        return pd.DataFrame(
            columns=[
                "category",
                "abc_class",
                "sku_count",
                "inventory_value",
                "dead_stock_cash",
            ]
        )
    summary_source = metrics.copy()
    summary_source["dead_stock_cash"] = summary_source["trapped_cash"].where(
        summary_source["is_dead_stock"], 0.0
    )
    return (
        summary_source.groupby(["category", "abc_class"], as_index=False)
        .agg(
            sku_count=("sku_id", "count"),
            inventory_value=("inventory_value", "sum"),
            dead_stock_cash=("dead_stock_cash", "sum"),
        )
        .sort_values(["category", "abc_class"])
        .reset_index(drop=True)
    )


def summarize_abc_capital(metrics: pd.DataFrame) -> pd.DataFrame:
    """Aggregate 90-day revenue share and on-hand capital by ABC class."""
    if metrics.empty:
        return pd.DataFrame(
            columns=["abc_class", "revenue_90d", "revenue_share_pct", "trapped_capital"]
        )
    summary = (
        metrics.groupby("abc_class", as_index=False)
        .agg(revenue_90d=("revenue_90d", "sum"), trapped_capital=("trapped_cash", "sum"))
        .sort_values("abc_class")
        .reset_index(drop=True)
    )
    total_revenue = float(summary["revenue_90d"].sum())
    summary["revenue_share_pct"] = (
        summary["revenue_90d"] / total_revenue * 100.0 if total_revenue > 0 else 0.0
    )
    return summary


def estimated_safety_stock(
    daily_sales_std: float, lead_time_days: float, z_score: float = SERVICE_LEVEL_Z
) -> float:
    """Calculate the standard safety-stock buffer for a demand standard deviation."""
    if daily_sales_std < 0 or lead_time_days < 0 or z_score < 0:
        raise ValueError("Demand variability, lead time, and Z score must be non-negative.")
    return z_score * daily_sales_std * math.sqrt(lead_time_days)

