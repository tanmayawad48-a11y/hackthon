"""Streamlit dashboard for StockSense MSME inventory decisions."""

from __future__ import annotations

import sqlite3

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from src.analytics import (
    calculate_inventory_metrics,
    summarize_abc_capital,
    summarize_category_abc,
)
from src.database import (
    DB_PATH,
    SAMPLE_CSV_PATH,
    add_inventory_item,
    apply_clearance,
    apply_restock,
    get_inventory,
    get_recent_action_logs,
    import_inventory_records,
    initialize_database,
    reset_to_default_inventory,
)
from src.validator import validate_inventory_csv

st.set_page_config(page_title="StockSense | MSME Inventory Optimizer", layout="wide")


def format_inr(value: float | int) -> str:
    """Format a numeric value with Indian digit grouping and INR symbol."""
    amount = float(value)
    rounded_amount = round(abs(amount) + 1e-9, 2)
    whole, paise = f"{rounded_amount:.2f}".split(".")
    if len(whole) > 3:
        last_three = whole[-3:]
        leading = whole[:-3]
        groups: list[str] = []
        while len(leading) > 2:
            groups.insert(0, leading[-2:])
            leading = leading[:-2]
        if leading:
            groups.insert(0, leading)
        whole = f"{','.join(groups)},{last_three}"
    sign = "-" if amount < 0 else ""
    return f"{sign}₹{whole}.{paise}"


def _money_column_config() -> dict[str, object]:
    """Return shared Streamlit display formatting for monetary values."""
    return {
        "inventory_value": st.column_config.NumberColumn("Inventory Value", format="₹%.2f"),
        "dead_stock_cash": st.column_config.NumberColumn("Dead-Stock Cash", format="₹%.2f"),
        "unit_cost": st.column_config.NumberColumn("Unit Cost", format="₹%.2f"),
        "selling_price": st.column_config.NumberColumn("Selling Price", format="₹%.2f"),
        "reorder_point": st.column_config.NumberColumn("Reorder Point", format="%.1f"),
        "estimated_order_cost": st.column_config.NumberColumn(
            "Estimated Order Cost", format="₹%.2f"
        ),
        "trapped_cash": st.column_config.NumberColumn("Trapped Capital", format="₹%.2f"),
        "recoverable_cash": st.column_config.NumberColumn("Recoverable Cash", format="₹%.2f"),
    }


def _run_sidebar(inventory: pd.DataFrame) -> tuple[float, int, list[str], list[str]]:
    """Render simulation, filters, and CSV data-management controls."""
    categories = sorted(inventory["category"].dropna().unique().tolist())
    with st.sidebar:
        st.title("StockSense")
        st.caption("Inventory intelligence for MSME distributors")
        st.subheader("What-If Stress Simulator")
        demand_surge = st.slider(
            "Demand Surge (%)", min_value=-30, max_value=100, value=0, step=5
        )
        supplier_delay = st.slider(
            "Supplier Delay (+Days)", min_value=0, max_value=30, value=0, step=1
        )
        st.caption("Scenario values change recommendations without changing stored stock.")

        st.subheader("Filters")
        selected_categories = st.multiselect(
            "Category", options=categories, default=categories
        )
        selected_abc = st.multiselect(
            "ABC Class", options=["A", "B", "C"], default=["A", "B", "C"]
        )

        st.divider()
        st.subheader("Data Management")
        st.download_button(
            "Download sample CSV template",
            data=SAMPLE_CSV_PATH.read_bytes(),
            file_name="sample_msme_data.csv",
            mime="text/csv",
            use_container_width=True,
        )
        uploaded_file = st.file_uploader("Upload inventory CSV", type=["csv"])
        if uploaded_file is not None:
            try:
                uploaded_df = pd.read_csv(uploaded_file)
                is_valid, errors, cleaned_df = validate_inventory_csv(uploaded_df)
                if not is_valid:
                    for error in errors:
                        st.error(error)
                else:
                    st.success(f"CSV validated: {len(cleaned_df)} inventory row(s).")
                    if st.button("Import validated CSV", use_container_width=True):
                        count = import_inventory_records(cleaned_df)
                        st.success(f"Imported or updated {count} SKU(s).")
                        st.rerun()
            except (UnicodeDecodeError, pd.errors.ParserError, ValueError) as error:
                st.error(f"Could not read this CSV: {error}")

        if st.button("Reset to Default 50 SKUs", type="secondary", use_container_width=True):
            try:
                count = reset_to_default_inventory()
                st.success(f"Restored {count} default SKUs and cleared the action log.")
                st.rerun()
            except (OSError, sqlite3.Error) as error:
                st.error(f"Could not reset inventory: {error}")

    return float(demand_surge), int(supplier_delay), selected_categories, selected_abc


def _render_executive_overview(metrics: pd.DataFrame) -> None:
    """Render catalog KPIs and category/class working-capital summary."""
    dead = metrics[metrics["is_dead_stock"]]
    total_inventory_value = float(metrics["inventory_value"].sum())
    trapped_dead_stock = float(dead["trapped_cash"].sum())
    at_risk_count = int(metrics["stockout_risk"].sum())
    recoverable_cash = float(dead["recoverable_cash"].sum())

    columns = st.columns(4)
    columns[0].metric("Total Inventory Value", format_inr(total_inventory_value))
    columns[1].metric("Cash Trapped in Dead Stock", format_inr(trapped_dead_stock))
    columns[2].metric("SKUs at Stockout Risk (<14 Days)", f"{at_risk_count:,}")
    columns[3].metric("Recoverable Cash via Clearance", format_inr(recoverable_cash))
    st.caption(f"Showing {len(metrics)} SKU(s) after the active sidebar filters.")

    st.subheader("Inventory Breakdown by Category and ABC Class")
    summary = summarize_category_abc(metrics).rename(
        columns={"sku_count": "SKU Count", "abc_class": "ABC Class"}
    )
    if summary.empty:
        st.info("No inventory matches the selected filters.")
    else:
        st.dataframe(
            summary,
            hide_index=True,
            use_container_width=True,
            column_config=_money_column_config(),
        )


def _render_abc_and_dead_stock(metrics: pd.DataFrame) -> None:
    """Render interactive inventory-turnover and ABC capital visualizations."""
    st.subheader("Inventory Value vs. Days Since Last Sale")
    if metrics.empty:
        st.info("Choose at least one category and ABC class to view the charts.")
        return

    scatter = px.scatter(
        metrics,
        x="inventory_value",
        y="days_since_last_sale",
        color="stock_status",
        color_discrete_map={
            "Stockout Risk": "#e05252",
            "Healthy": "#2b8a78",
            "Dead Stock": "#d9982e",
        },
        hover_data={
            "sku_id": True,
            "product_name": True,
            "category": True,
            "current_stock": True,
            "days_until_stockout": ":.1f",
            "abc_class": True,
            "inventory_value": ":,.2f",
        },
        labels={
            "inventory_value": "Inventory Value (₹)",
            "days_since_last_sale": "Days Since Last Sale",
            "stock_status": "Inventory Status",
        },
        title="Capital tied up against product movement",
    )
    scatter.update_layout(
        legend_title_text="Inventory Status",
        margin=dict(l=10, r=10, t=55, b=10),
        height=430,
    )
    scatter.update_xaxes(tickprefix="₹", separatethousands=True)
    st.plotly_chart(scatter, use_container_width=True)

    st.subheader("ABC Revenue Share vs. Trapped Capital")
    abc_summary = summarize_abc_capital(metrics)
    figure = make_subplots(specs=[[{"secondary_y": True}]])
    figure.add_trace(
        go.Bar(
            x=abc_summary["abc_class"],
            y=abc_summary["trapped_capital"],
            name="Trapped Capital",
            marker_color="#d9982e",
            hovertemplate="Class %{x}<br>Capital ₹%{y:,.2f}<extra></extra>",
        ),
        secondary_y=False,
    )
    figure.add_trace(
        go.Scatter(
            x=abc_summary["abc_class"],
            y=abc_summary["revenue_share_pct"],
            name="90-Day Revenue Share",
            mode="lines+markers",
            line=dict(color="#286b85", width=3),
            marker=dict(size=9),
            hovertemplate="Class %{x}<br>Revenue share %{y:.1f}%<extra></extra>",
        ),
        secondary_y=True,
    )
    figure.update_layout(
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=10, r=10, t=30, b=10),
        height=360,
    )
    figure.update_yaxes(title_text="Trapped Capital (₹)", tickprefix="₹", secondary_y=False)
    figure.update_yaxes(title_text="Revenue Share (%)", ticksuffix="%", secondary_y=True)
    figure.update_xaxes(title_text="ABC Class", categoryorder="array", categoryarray=["A", "B", "C"])
    st.plotly_chart(figure, use_container_width=True)


def _render_restock_editor(urgent: pd.DataFrame) -> None:
    """Allow a user to confirm one or more recommended replenishments."""
    st.markdown("#### Mark items restocked")
    if urgent.empty:
        st.success("No non-dead-stock items are currently at or below reorder point.")
        return

    editor_data = urgent[
        [
            "sku_id",
            "product_name",
            "category",
            "reorder_point",
            "recommended_order_qty",
            "estimated_order_cost",
        ]
    ].copy()
    editor_data.insert(0, "mark", False)
    editor_data = editor_data.rename(
        columns={
            "mark": "Mark",
            "sku_id": "SKU ID",
            "product_name": "Product",
            "category": "Category",
            "reorder_point": "Reorder Point",
            "recommended_order_qty": "Receive Quantity",
            "estimated_order_cost": "Estimated Cost (₹)",
        }
    )
    edited = st.data_editor(
        editor_data,
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
        key="restock_action_editor",
        column_config={
            "Mark": st.column_config.CheckboxColumn("Mark", default=False),
            "SKU ID": st.column_config.TextColumn("SKU ID", disabled=True),
            "Product": st.column_config.TextColumn("Product", disabled=True),
            "Category": st.column_config.TextColumn("Category", disabled=True),
            "Reorder Point": st.column_config.NumberColumn(
                "Reorder Point", format="%.1f", disabled=True
            ),
            "Receive Quantity": st.column_config.NumberColumn(
                "Receive Quantity", min_value=1, step=1
            ),
            "Estimated Cost (₹)": st.column_config.NumberColumn(
                "Estimated Cost (₹)", format="₹%.2f", disabled=True
            ),
        },
    )
    if st.button("Mark selected items restocked", key="apply_restock_button"):
        selected = edited[edited["Mark"]]
        if selected.empty:
            st.warning("Select at least one SKU in the table first.")
            return
        try:
            completed = 0
            for row in selected.to_dict(orient="records"):
                quantity = int(row["Receive Quantity"])
                if apply_restock(str(row["SKU ID"]), quantity):
                    completed += 1
            st.success(f"Recorded restock for {completed} SKU(s) and updated on-hand stock.")
            st.rerun()
        except (sqlite3.Error, ValueError, TypeError) as error:
            st.error(f"Could not record the restock: {error}")


def _render_clearance_editor(dead_stock: pd.DataFrame) -> None:
    """Allow clearance recommendations to be persisted to the action log."""
    st.markdown("#### Apply clearance recommendation")
    if dead_stock.empty:
        st.success("No dead-stock SKUs match the current filters.")
        return

    clearance = dead_stock[
        ["sku_id", "product_name", "category", "current_stock", "discount_rate", "recoverable_cash"]
    ].copy()
    clearance.insert(0, "mark", False)
    clearance["discount_pct"] = (clearance.pop("discount_rate") * 100).round().astype(int)
    clearance = clearance.rename(
        columns={
            "mark": "Mark",
            "sku_id": "SKU ID",
            "product_name": "Product",
            "category": "Category",
            "current_stock": "Units on Hand",
            "recoverable_cash": "Recoverable Cash (₹)",
            "discount_pct": "Discount (%)",
        }
    )
    edited = st.data_editor(
        clearance,
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
        key="clearance_action_editor",
        column_config={
            "Mark": st.column_config.CheckboxColumn("Mark", default=False),
            "SKU ID": st.column_config.TextColumn("SKU ID", disabled=True),
            "Product": st.column_config.TextColumn("Product", disabled=True),
            "Category": st.column_config.TextColumn("Category", disabled=True),
            "Units on Hand": st.column_config.NumberColumn("Units on Hand", disabled=True),
            "Discount (%)": st.column_config.NumberColumn("Discount (%)", disabled=True),
            "Recoverable Cash (₹)": st.column_config.NumberColumn(
                "Recoverable Cash (₹)", format="₹%.2f", disabled=True
            ),
        },
    )
    if st.button("Apply selected clearance", key="apply_clearance_button"):
        selected = edited[edited["Mark"]]
        if selected.empty:
            st.warning("Select at least one SKU in the table first.")
            return
        try:
            completed = 0
            for row in selected.to_dict(orient="records"):
                rate = float(row["Discount (%)"]) / 100.0
                if apply_clearance(str(row["SKU ID"]), rate):
                    completed += 1
            st.success(f"Logged clearance recommendations for {completed} SKU(s).")
            st.rerun()
        except (sqlite3.Error, ValueError, TypeError) as error:
            st.error(f"Could not record clearance: {error}")


def _render_action_center(metrics: pd.DataFrame) -> None:
    """Render replenishment and clearance actions with a downloadable plan."""
    urgent = metrics[metrics["order_now"]].sort_values(
        ["days_until_stockout", "recommended_order_qty"], ascending=[True, False]
    )
    dead_stock = metrics[metrics["is_dead_stock"]].sort_values(
        ["discount_rate", "trapped_cash"], ascending=[False, False]
    )

    st.subheader("Order Today")
    if urgent.empty:
        st.success("No urgent purchase orders are recommended for this view.")
    else:
        urgent_table = urgent[
            [
                "sku_id",
                "product_name",
                "category",
                "current_stock",
                "days_until_stockout",
                "reorder_point",
                "recommended_order_qty",
                "estimated_order_cost",
            ]
        ].rename(columns={"days_until_stockout": "Days Until Stockout"})
        st.dataframe(
            urgent_table,
            hide_index=True,
            use_container_width=True,
            column_config={
                **_money_column_config(),
                "Days Until Stockout": st.column_config.NumberColumn(
                    "Days Until Stockout", format="%.1f"
                ),
            },
        )
    _render_restock_editor(urgent)

    st.divider()
    st.subheader("Discount Now")
    if dead_stock.empty:
        st.success("No clearance recommendations are available for this view.")
    else:
        clearance_table = dead_stock[
            [
                "sku_id",
                "product_name",
                "category",
                "current_stock",
                "days_since_last_sale",
                "days_until_stockout",
                "discount_rate",
                "trapped_cash",
                "recoverable_cash",
            ]
        ].copy()
        clearance_table["discount_rate"] = (clearance_table["discount_rate"] * 100).round().astype(int)
        clearance_table = clearance_table.rename(
            columns={
                "days_since_last_sale": "Days Since Last Sale",
                "days_until_stockout": "Days Until Stockout",
                "discount_rate": "Discount (%)",
            }
        )
        st.dataframe(
            clearance_table,
            hide_index=True,
            use_container_width=True,
            column_config={
                **_money_column_config(),
                "Days Since Last Sale": st.column_config.NumberColumn(
                    "Days Since Last Sale", format="%d"
                ),
                "Days Until Stockout": st.column_config.NumberColumn(
                    "Days Until Stockout", format="%.1f"
                ),
            },
        )
    _render_clearance_editor(dead_stock)

    action_plan_parts: list[pd.DataFrame] = []
    if not urgent.empty:
        order_plan = urgent[
            ["sku_id", "product_name", "category", "recommended_order_qty", "estimated_order_cost"]
        ].copy()
        order_plan["recommended_action"] = "Order Now"
        order_plan["discount_pct"] = 0
        order_plan["recoverable_cash"] = 0.0
        action_plan_parts.append(order_plan)
    if not dead_stock.empty:
        clearance_plan = dead_stock[
            ["sku_id", "product_name", "category", "discount_rate", "recoverable_cash"]
        ].copy()
        clearance_plan["recommended_order_qty"] = 0
        clearance_plan["estimated_order_cost"] = 0.0
        clearance_plan["recommended_action"] = "Discount Now"
        clearance_plan["discount_pct"] = (clearance_plan.pop("discount_rate") * 100).round().astype(int)
        action_plan_parts.append(clearance_plan)
    action_plan = (
        pd.concat(action_plan_parts, ignore_index=True)
        if action_plan_parts
        else pd.DataFrame(
            columns=[
                "sku_id",
                "product_name",
                "category",
                "recommended_action",
                "recommended_order_qty",
                "estimated_order_cost",
                "discount_pct",
                "recoverable_cash",
            ]
        )
    )
    st.download_button(
        "Download Action Plan (CSV)",
        data=action_plan.to_csv(index=False).encode("utf-8"),
        file_name="stocksense_action_plan.csv",
        mime="text/csv",
        use_container_width=True,
    )


def _render_inventory_manager() -> None:
    """Render a validated add-SKU form and recent persisted action history."""
    st.subheader("Add a New SKU")
    with st.form("add_inventory_item_form", clear_on_submit=True):
        columns = st.columns(3)
        sku_id = columns[0].text_input("SKU ID", max_chars=32)
        product_name = columns[1].text_input("Product Name", max_chars=120)
        category = columns[2].selectbox(
            "Category",
            [
                "FMCG",
                "Beverages",
                "Personal Care",
                "OTC Pharma",
                "Packaged Staples",
            ],
        )
        columns = st.columns(4)
        unit_cost = columns[0].number_input("Unit Cost (₹)", min_value=0.0, value=0.0, step=1.0)
        selling_price = columns[1].number_input(
            "Selling Price (₹)", min_value=0.0, value=0.0, step=1.0
        )
        current_stock = columns[2].number_input(
            "Current Stock", min_value=0, value=0, step=1
        )
        units_sold_90d = columns[3].number_input(
            "Units Sold in 90 Days", min_value=0, value=0, step=1
        )
        columns = st.columns(4)
        daily_sales_std = columns[0].number_input(
            "Daily Sales Standard Deviation", min_value=0.0, value=0.0, step=0.1
        )
        lead_time_days = columns[1].number_input(
            "Supplier Lead Time (Days)", min_value=0, value=1, step=1
        )
        days_since_last_sale = columns[2].number_input(
            "Days Since Last Sale", min_value=0, value=0, step=1
        )
        days_to_expiry = columns[3].number_input(
            "Days to Expiry (999 = non-perishable)", min_value=0, value=999, step=1
        )
        submitted = st.form_submit_button("Add SKU", type="primary")

    if submitted:
        new_record = pd.DataFrame(
            [
                {
                    "sku_id": sku_id,
                    "product_name": product_name,
                    "category": category,
                    "unit_cost": unit_cost,
                    "selling_price": selling_price,
                    "current_stock": current_stock,
                    "units_sold_90d": units_sold_90d,
                    "daily_sales_std": daily_sales_std,
                    "lead_time_days": lead_time_days,
                    "days_since_last_sale": days_since_last_sale,
                    "days_to_expiry": days_to_expiry,
                }
            ]
        )
        is_valid, errors, cleaned = validate_inventory_csv(new_record)
        if not is_valid:
            for error in errors:
                st.error(error)
        else:
            try:
                add_inventory_item(cleaned.iloc[0].to_dict())
                st.success(f"Added {sku_id.strip()} to inventory.")
                st.rerun()
            except sqlite3.IntegrityError:
                st.error("That SKU ID already exists. Choose a unique ID.")
            except (sqlite3.Error, ValueError) as error:
                st.error(f"Could not add this SKU: {error}")

    st.divider()
    st.subheader("Recent Action Log")
    try:
        action_logs = get_recent_action_logs(limit=50)
        if action_logs.empty:
            st.info("Restock and clearance actions will appear here after they are recorded.")
        else:
            if "discount_rate" in action_logs:
                action_logs["discount_rate"] = action_logs["discount_rate"].map(
                    lambda rate: f"{rate:.0%}" if pd.notna(rate) else "—"
                )
            st.dataframe(action_logs, hide_index=True, use_container_width=True)
    except sqlite3.Error as error:
        st.error(f"Could not load the action log: {error}")


def main() -> None:
    """Initialize persistence, then render the open, seeded StockSense dashboard."""
    try:
        initialize_database(DB_PATH)
        inventory = get_inventory(DB_PATH)
    except (OSError, sqlite3.Error, ValueError) as error:
        st.error(f"StockSense could not load its inventory database: {error}")
        st.stop()

    demand_surge, supplier_delay, categories, abc_classes = _run_sidebar(inventory)
    all_metrics = calculate_inventory_metrics(
        inventory,
        demand_surge_pct=demand_surge,
        supplier_delay_days=supplier_delay,
    )
    metrics = all_metrics[
        all_metrics["category"].isin(categories) & all_metrics["abc_class"].isin(abc_classes)
    ].copy()

    st.title("StockSense")
    st.caption(
        "Inventory intelligence and working-capital decisions for Indian MSME distributors. "
        "Recommendations use the current 90-day sample or uploaded inventory data."
    )
    if demand_surge or supplier_delay:
        st.info(
            f"What-if scenario active: demand {demand_surge:+.0f}% · "
            f"supplier delay +{supplier_delay} day(s). Stored inventory is unchanged."
        )

    overview_tab, abc_tab, action_tab, manager_tab = st.tabs(
        [
            "Executive Overview",
            "ABC & Dead-Stock Radar",
            "Order Today vs. Discount Now",
            "Inventory Manager & Action Logs",
        ]
    )
    with overview_tab:
        _render_executive_overview(metrics)
    with abc_tab:
        _render_abc_and_dead_stock(metrics)
    with action_tab:
        _render_action_center(metrics)
    with manager_tab:
        _render_inventory_manager()


if __name__ == "__main__":
    main()

