"""Unit tests for StockSense's deterministic inventory calculations."""

import math

import pandas as pd
import pytest

from src.analytics import (
    calculate_inventory_metrics,
    estimated_safety_stock,
    summarize_abc_capital,
)


def _inventory_row(**overrides: object) -> pd.DataFrame:
    row: dict[str, object] = {
        "sku_id": "SKU-TEST",
        "product_name": "Sample product",
        "category": "FMCG",
        "unit_cost": 10.0,
        "selling_price": 15.0,
        "current_stock": 30,
        "units_sold_90d": 90,
        "daily_sales_std": 1.0,
        "lead_time_days": 5,
        "days_since_last_sale": 1,
        "days_to_expiry": 999,
    }
    row.update(overrides)
    return pd.DataFrame([row])


def test_safety_stock_and_reorder_point_match_standard_formula() -> None:
    result = calculate_inventory_metrics(_inventory_row())
    expected_safety_stock = 1.65 * 1.0 * 5**0.5
    assert result.loc[0, "average_daily_sales"] == pytest.approx(1.0)
    assert result.loc[0, "safety_stock"] == pytest.approx(expected_safety_stock)
    assert result.loc[0, "reorder_point"] == pytest.approx(5.0 + expected_safety_stock)


def test_recommended_order_quantity_targets_thirty_days_and_safety_buffer() -> None:
    result = calculate_inventory_metrics(_inventory_row(current_stock=10))
    expected = int(math.ceil(30 + 1.65 * 5**0.5 - 10))
    assert result.loc[0, "recommended_order_qty"] == expected
    assert result.loc[0, "estimated_order_cost"] == expected * 10.0


def test_order_now_is_suppressed_for_dead_stock() -> None:
    result = calculate_inventory_metrics(
        _inventory_row(current_stock=0, days_since_last_sale=60)
    )
    assert bool(result.loc[0, "is_dead_stock"])
    assert not bool(result.loc[0, "order_now"])


def test_zero_sales_never_divides_by_zero_and_flags_non_moving_stock() -> None:
    result = calculate_inventory_metrics(
        _inventory_row(units_sold_90d=0, current_stock=20, days_since_last_sale=10)
    )
    assert result.loc[0, "days_until_stockout"] == 999.0
    assert bool(result.loc[0, "is_dead_stock"])
    assert result.loc[0, "discount_rate"] == pytest.approx(0.15)


def test_abc_classification_respects_cumulative_revenue_boundaries() -> None:
    rows = pd.DataFrame(
        [
            {**_inventory_row(sku_id="SKU-A", units_sold_90d=40).iloc[0].to_dict(), "selling_price": 10},
            {**_inventory_row(sku_id="SKU-B", units_sold_90d=30).iloc[0].to_dict(), "selling_price": 10},
            {**_inventory_row(sku_id="SKU-C", units_sold_90d=20).iloc[0].to_dict(), "selling_price": 10},
            {**_inventory_row(sku_id="SKU-D", units_sold_90d=10).iloc[0].to_dict(), "selling_price": 10},
        ]
    )
    result = calculate_inventory_metrics(rows).set_index("sku_id")
    assert result.loc["SKU-A", "abc_class"] == "A"
    assert result.loc["SKU-B", "abc_class"] == "A"
    assert result.loc["SKU-C", "abc_class"] == "B"
    assert result.loc["SKU-D", "abc_class"] == "C"


def test_idle_sixty_days_flags_dead_stock_and_twenty_percent_clearance() -> None:
    result = calculate_inventory_metrics(
        _inventory_row(days_since_last_sale=60, current_stock=20)
    )
    assert bool(result.loc[0, "is_dead_stock"])
    assert result.loc[0, "discount_rate"] == pytest.approx(0.20)


def test_idle_ninety_days_uses_urgent_thirty_percent_clearance() -> None:
    result = calculate_inventory_metrics(
        _inventory_row(days_since_last_sale=90, current_stock=20)
    )
    assert result.loc[0, "discount_rate"] == pytest.approx(0.30)


def test_expiry_at_forty_five_days_flags_dead_stock_and_thirty_percent_discount() -> None:
    result = calculate_inventory_metrics(_inventory_row(days_to_expiry=45))
    assert bool(result.loc[0, "is_dead_stock"])
    assert result.loc[0, "discount_rate"] == pytest.approx(0.30)


def test_more_than_180_days_supply_gets_fifteen_percent_discount() -> None:
    result = calculate_inventory_metrics(
        _inventory_row(current_stock=181, units_sold_90d=90)
    )
    assert result.loc[0, "days_until_stockout"] > 180
    assert bool(result.loc[0, "is_dead_stock"])
    assert result.loc[0, "discount_rate"] == pytest.approx(0.15)


def test_demand_surge_and_supplier_delay_increase_rop_and_reduce_runway() -> None:
    inventory = _inventory_row(current_stock=30)
    baseline = calculate_inventory_metrics(inventory)
    stressed = calculate_inventory_metrics(
        inventory, demand_surge_pct=50, supplier_delay_days=5
    )
    assert stressed.loc[0, "reorder_point"] > baseline.loc[0, "reorder_point"]
    assert stressed.loc[0, "days_until_stockout"] < baseline.loc[0, "days_until_stockout"]
    assert inventory.loc[0, "current_stock"] == 30


def test_stress_parameters_outside_supported_ranges_are_rejected() -> None:
    with pytest.raises(ValueError):
        calculate_inventory_metrics(_inventory_row(), demand_surge_pct=101)
    with pytest.raises(ValueError):
        calculate_inventory_metrics(_inventory_row(), supplier_delay_days=-1)


def test_safety_stock_rejects_negative_inputs() -> None:
    with pytest.raises(ValueError):
        estimated_safety_stock(-1.0, 3.0)


def test_abc_summary_reports_class_revenue_share_and_trapped_capital() -> None:
    metrics = calculate_inventory_metrics(
        pd.concat(
            [
                _inventory_row(sku_id="SKU-A", units_sold_90d=60),
                _inventory_row(sku_id="SKU-B", units_sold_90d=20),
                _inventory_row(sku_id="SKU-C", units_sold_90d=20),
            ],
            ignore_index=True,
        )
    )
    summary = summarize_abc_capital(metrics).set_index("abc_class")
    assert summary.loc["A", "revenue_share_pct"] == pytest.approx(60.0)
    assert summary.loc["B", "revenue_share_pct"] == pytest.approx(20.0)

