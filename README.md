# StockSense — MSME Inventory & Dead-Stock Optimizer

## Project Title & Live Demo Link

**Project:** StockSense — MSME Inventory & Dead-Stock Optimizer    
**Public GitHub repository:** `[https://github.com/tanmayawad48-a11y/google-hackthon]`

The app opens directly to a populated dashboard. It has no login or signup flow. Its default 50-SKU dataset is synthetic and is included for demonstration and evaluation.

## Problem Statement & Chosen Vertical

**Chosen vertical:** Industries — Inventory Management, Business Analytics & Intelligent Decision-Making.

Indian micro, small, and medium distributors often track hundreds of products in spreadsheets or basic billing systems. Those tools record transactions but do not identify the right reorder point, expose cash tied up in slow-moving goods, or show the effect of supplier delays. The result can be lost sales from stockouts and avoidable working capital tied up in overstock or expiry-risk inventory.

## Solution & Key Features

StockSense converts a simple inventory catalog and 90-day sales history into explainable actions:

- **ABC prioritization:** ranks products by 90-day sales revenue and groups them by cumulative contribution: A through 70%, B through 90%, then C.
- **Safety Stock and Reorder Point:** uses a 95% service factor (`Z = 1.65`) and supplier lead time to estimate a reorder trigger and a 30-day target order quantity.
- **Dead-Stock and clearance engine:** flags products with at least 60 idle days, more than 180 days of supply, or expiry within 45 days. It proposes 30%, 20%, or 15% clearance tiers and estimates recoverable cash.
- **What-If simulator:** applies a demand change from -30% to +100% and a supplier delay from 0 to 30 days to the calculations without changing persisted inventory.
- **Action center:** supports restock confirmations, clearance audit entries, and a downloadable CSV action plan.
- **Data management:** validates CSV uploads before persistence, includes a sample CSV download, supports new SKUs, and can restore the default sample data.

## Architecture & Tech Stack

The code keeps the Streamlit interface, SQLite persistence, pure calculations, and input validation in separate modules.

```text
repository-root/
├── app.py
├── src/
│   ├── __init__.py
│   ├── analytics.py
│   ├── database.py
│   └── validator.py
├── tests/
│   ├── test_analytics.py
│   └── test_validator.py
├── data/
│   └── sample_msme_data.csv
├── requirements.txt
├── .gitignore
└── README.md
```

| Layer | Technology | Purpose |
| --- | --- | --- |
| Language | Python 3.10+ | Fast iteration and data calculations |
| UI and app | Streamlit | Public interactive dashboard, filters, forms, and CSV upload |
| Persistence | SQLite (`sqlite3`) | Embedded inventory and action history without external credentials |
| Analytics | Pandas and NumPy | Reorder math, ABC groups, clearance flags, and scenario calculations |
| Visuals | Plotly | Interactive inventory turnover and ABC capital charts |
| Automated tests | Pytest | Unit tests for calculations and input validation |

## Database Schema & Synthetic Data

On first launch, StockSense creates `data/stocksense.db` and seeds it from the checked-in `data/sample_msme_data.csv` when the inventory table is empty. The seed catalog contains 50 synthetic Indian FMCG, beverage, personal-care, packaged-staple, and OTC-pharma SKUs. It intentionally includes fast movers, healthy items, non-moving goods, overstock, and expiry-risk examples. The figures are sample data, not supplier or market quotes.

The `inventory` table stores product identity, category, cost and selling prices in INR, current stock, 90-day units sold, daily demand variability, lead time, days since the last sale, and days to expiry. The `action_logs` table records restock quantities and clearance recommendations with timestamps. Restocks update on-hand quantity; clearance actions are logged as recommendations and do not alter stock on hand.

SQLite is local to the running deployment. Streamlit Community Cloud's local filesystem may reset when an app is redeployed or restarted, so use the sample seed or re-upload the business CSV when durable hosted storage is needed.

## Security, Validation & Testing

- SQL values are passed through SQLite `?` parameters, including inserts, updates, lookups, and CSV bulk imports.
- CSVs are checked for required columns, numeric types, negative values, integer-only quantities, duplicate or blank SKU IDs, and sanitized text before the database is changed.
- Database constraints provide an additional check against negative stock and prices.
- No API keys, credentials, or hardcoded secrets are required. `.env`, Streamlit secrets, local virtual environments, caches, and the runtime SQLite database are ignored by Git.
- The test suite covers reorder and safety-stock math, zero-sales behavior, ABC boundaries, dead-stock rules, stress simulation, and malformed CSV inputs.

Run the tests locally with:

```bash
pytest -v
```

## Assumptions & Limitations

- Safety stock assumes approximately normal daily demand and uses a fixed 95% service factor of `Z = 1.65`.
- Demand velocity uses a rolling 90-day total divided by 90; the dashboard does not train a seasonal forecast model.
- The what-if simulator applies a uniform demand adjustment and supplier delay across products.
- The model represents one warehouse and does not currently enforce supplier minimum order quantities or bulk discounts.
- Default catalog data is synthetic until a user uploads their own CSV.
- Expiry is represented as days to expiry; use `999` for non-perishable products or leave the CSV field blank.

## Local Setup & Running Tests

1. Install Python 3.10 or newer.
2. Create and activate a virtual environment (recommended).
3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Start the website:

   ```bash
   streamlit run app.py
   ```

5. Run the unit tests:

   ```bash
   pytest -v
   ```

For Streamlit Community Cloud, connect the public GitHub repository, select the `main` branch and `app.py`, then add the resulting public URL under **Project Title & Live Demo Link**. Keep the repository on one branch and exclude the generated SQLite database so the checked-in source stays small.

