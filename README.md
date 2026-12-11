# StockSense — Intelligent Multi-Warehouse Inventory Engine

> Cloud Forge AI Hackathon '26 · AWS Student Builder Group, UET Lahore · Problem statement: **StockSense**

StockSense is a backend system that **tracks inventory across multiple warehouses, reserves stock for orders,
records every stock movement, and moves stock between warehouses — without ever overselling**, even when many
requests arrive at the same instant.

* **Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 · PostgreSQL 16 (or SQLite) · pytest
* **Interactive API docs (Swagger UI):** `http://localhost:8000/docs`
* **Tests:** 38 automated tests (10 of them concurrency tests) — passing on **both** SQLite and PostgreSQL 16
* **Postman:** import `postman/StockSense.postman_collection.json` (46 requests, 55 assertions, all passing via Newman)

---

## 1. Requirements checklist

| Requirement (from the brief) | How it is implemented | Proven by |
|---|---|---|
| **Product & warehouse setup** — create products/warehouses, keep quantity per product per location | `POST/GET/PATCH/DELETE /products`, `/warehouses`; table `stock_levels` = one row per (product, warehouse) | `tests/test_catalog.py` |
| **Stock movements** — incoming, outgoing, adjustments with history | `POST /movements` (`IN`, `OUT`, `ADJUSTMENT`) + append-only ledger `stock_movements`, `GET /movements` with filters | `tests/test_movements.py`, ledger invariant test |
| **Order reservation** — reserve on order, release on cancel | `POST /reservations`, `/reservations/{id}/cancel`, `/reservations/{id}/fulfill` | `tests/test_reservations.py` |
| **Overselling prevention** — simultaneous requests can't reserve more than available | Atomic guarded SQL (`UPDATE ... WHERE on_hand - reserved >= qty`) + DB `CHECK` constraints | `tests/test_concurrency.py`, `scripts/concurrency_demo.py` |
| **Warehouse transfers** — consistent quantities | `POST /transfers`: remove + add + 2 ledger rows in one transaction | `tests/test_transfers.py` + concurrency tests |
| **Data & APIs** — stock levels, reservations, movements, transfers | 26 REST endpoints under `/api/v1`, pagination + filters | Swagger UI, Postman |
| *Nice:* **Low-stock alerts** | Per-product threshold, `GET /alerts`, `GET /stock/low-stock`, auto-resolve on restock | `tests/test_alerts.py` |
| *Nice:* **Idempotent reservation requests** | `Idempotency-Key` header (replay-safe, race-safe) | `tests/test_idempotency.py` |
| *Nice:* **Swagger/Postman documentation** | Auto-generated Swagger at `/docs`, `docs/openapi.json`, Postman collection | — |
| *Nice:* **Unit tests & database design** | `tests/`, `docs/DATABASE.md` (ER diagram), `docs/ARCHITECTURE.md` | — |

Extra beyond the brief: warehouse auto-selection for order lines, all-or-nothing multi-item orders, `fulfill` flow
(reserved stock actually leaves), deadlock-free transfers, CI workflow, Docker setup.

---

## 2. Quick start

### Option A — Docker (PostgreSQL + API, one command)

```bash
docker compose up --build
```
API → http://localhost:8000 · Swagger → http://localhost:8000/docs

### Option B — Local, zero setup (SQLite)

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

### Option C — Local with PostgreSQL

```bash
# create a database first, then:
export DATABASE_URL=postgresql+psycopg2://USER:PASSWORD@localhost:5432/stocksense   # Windows (cmd): set DATABASE_URL=...
uvicorn app.main:app --workers 2
```

Settings come from environment variables or a `.env` file (see `.env.example`).

### Load sample data (optional, recommended before a demo)

```bash
python scripts/seed.py        # 3 warehouses, 6 products, opening stock (safe to run twice)
```

---

## 3. See it work: the overselling demo (60 seconds)

```bash
python scripts/concurrency_demo.py                      # 10 units of stock, 50 simultaneous buyers
python scripts/concurrency_demo.py --stock 7 --buyers 100
```

Expected output: exactly **10** orders accepted (`201`), **40** rejected (`409`), final `available = 0`, never negative:

```
  201 Created (order accepted) : 10
  409 Conflict (out of stock)  : 40
  Final stock -> on_hand=10 reserved=10 available=0
  RESULT: PASS - zero overselling
```

The same guarantee is asserted by the automated tests (see §6).

---

## 4. API overview (`/api/v1`)

| Area | Endpoints |
|---|---|
| Products | `POST /products` · `GET /products?q=&limit=&offset=` · `GET/PATCH/DELETE /products/{id}` |
| Warehouses | `POST /warehouses` · `GET /warehouses?q=` · `GET/PATCH/DELETE /warehouses/{id}` |
| Stock levels | `GET /stock?product_id=&warehouse_id=` · `GET /stock/{product_id}` (all warehouses + totals) · `GET /stock/{product_id}/{warehouse_id}` · `GET /stock/low-stock` |
| Movements | `POST /movements` (`IN`/`OUT`/`ADJUSTMENT`) · `GET /movements?product_id=&warehouse_id=&type=&reference=&date_from=&date_to=` · `GET /movements/{id}` |
| Reservations | `POST /reservations` (header `Idempotency-Key` optional) · `GET /reservations?status=&order_ref=` · `GET /reservations/{id}` · `POST /reservations/{id}/cancel` · `POST /reservations/{id}/fulfill` |
| Transfers | `POST /transfers` · `GET /transfers?product_id=&warehouse_id=` · `GET /transfers/{id}` |
| Alerts | `GET /alerts?status=OPEN\|RESOLVED&product_id=&warehouse_id=` |
| Health | `GET /health` |

Stock terms: `on_hand` (physical) − `reserved` (promised to open orders) = `available` (sellable).

### cURL examples

```bash
B=http://localhost:8000/api/v1

# 1. Create a warehouse and a product
curl -X POST $B/warehouses -H 'Content-Type: application/json' \
  -d '{"code":"LHR-01","name":"Lahore Central","location":"Lahore"}'
curl -X POST $B/products -H 'Content-Type: application/json' \
  -d '{"sku":"MOUSE-001","name":"Wireless Mouse","low_stock_threshold":20}'

# 2. Incoming stock: +100 units
curl -X POST $B/movements -H 'Content-Type: application/json' \
  -d '{"product_id":1,"warehouse_id":1,"type":"IN","quantity":100,"reference":"PO-5001","reason":"Supplier delivery"}'

# 3. Place an order (reserve stock). Idempotency-Key makes retries safe.
curl -i -X POST $B/reservations -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-key-1' \
  -d '{"order_ref":"ORD-9001","items":[{"product_id":1,"warehouse_id":1,"quantity":5}]}'
#   -> 201 {"id":1,"order_ref":"ORD-9001","status":"RESERVED","items":[...]}
#   (repeat the exact same command)  -> 200 + header "Idempotent-Replayed: true", stock reserved only once

# 4. Ask for more than is available -> clear 409
curl -X POST $B/reservations -H 'Content-Type: application/json' \
  -d '{"order_ref":"ORD-9002","items":[{"product_id":1,"warehouse_id":1,"quantity":9999}]}'
#   -> {"error":{"code":"INSUFFICIENT_STOCK","message":"Insufficient stock: product 1 in warehouse 1 has 95 available, 9999 requested", ...}}

# 5. Cancel (release) OR fulfil (ship) an order - use one of the two per order
curl -X POST $B/reservations/1/cancel
curl -X POST $B/reservations/1/fulfill

# 6. Transfer 25 units between warehouses
curl -X POST $B/transfers -H 'Content-Type: application/json' \
  -d '{"product_id":1,"from_warehouse_id":1,"to_warehouse_id":2,"quantity":25,"note":"rebalance"}'

# 7. Check stock, history and alerts
curl $B/stock/1                                  # per-warehouse levels + totals
curl "$B/movements?product_id=1"                 # full ledger, newest first
curl "$B/alerts?status=OPEN"                     # low-stock alerts
```

An order line may omit `warehouse_id`; the warehouse with the most available stock that can cover the whole line is chosen automatically.

### Error format

Every error has the same shape (`404` not found, `409` business conflict, `422` validation):

```json
{ "error": { "code": "INSUFFICIENT_STOCK", "message": "...", "available": 95, "requested": 9999 } }
```

---

## 5. How it works (short version)

* **Overselling prevention:** the rule lives *inside* the SQL write — `UPDATE stock_levels SET reserved = reserved + :q WHERE ... AND on_hand - reserved >= :q`. The database applies guard and update atomically, so two
  simultaneous requests can never both take the last units. DB `CHECK` constraints are a second safety net.
* **Consistency:** every service call is one transaction. A 5-item order or a transfer either fully succeeds or leaves no trace.
* **Auditability:** every change writes one row to an append-only ledger, so `on_hand == SUM(ledger deltas)` always (tested).
* **Retry-safety:** `Idempotency-Key` on reservations; cancel/fulfil use an atomic status transition so stock can't be released/shipped twice.
* **No deadlocks:** locks are always taken in a fixed order (transfers by warehouse id, order lines by product id).

Full explanation with diagrams: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · schema and ER diagram: [`docs/DATABASE.md`](docs/DATABASE.md).

---

## 6. Tests

```bash
pytest -q                                        # SQLite (default, uses a temp file)

# against PostgreSQL:
TEST_DATABASE_URL=postgresql+psycopg2://USER:PASSWORD@localhost:5432/stocksense_test pytest -q
```

| File | What it covers |
|---|---|
| `test_catalog.py` | product/warehouse CRUD, search, duplicates, validation, delete rules |
| `test_movements.py` | IN/OUT/ADJUSTMENT, history, cannot remove reserved or missing stock |
| `test_reservations.py` | reserve → cancel/fulfil, all-or-nothing orders, auto-warehouse, invalid states |
| `test_idempotency.py` | replay, key reuse with different body, failed requests don't burn the key |
| `test_transfers.py` | atomic transfer, insufficient stock, reserved units protected |
| `test_alerts.py` | alert opens/updates/resolves, threshold change |
| `test_concurrency.py` | 50 buyers/10 units, parallel cancel/fulfil, parallel idempotency key, opposite transfers (no deadlock), HTTP-level race, ledger invariant |

Postman: import `postman/StockSense.postman_collection.json`, then run the folder **“00 - Demo flow”** with the Collection Runner (set `baseUrl` if needed).
Optional CLI run: `npx newman run postman/StockSense.postman_collection.json --env-var baseUrl=http://localhost:8000`.

---

## 7. Project structure

```
app/
  main.py            FastAPI app, routers, health
  config.py          environment settings
  database.py        engine/session (SQLite + PostgreSQL), schema init
  models.py          tables, constraints, enums
  schemas.py         request/response models (drive Swagger)
  errors.py          domain errors -> JSON
  routers/           HTTP layer (products, warehouses, stock, movements, reservations, transfers, alerts)
  services/
    stock.py         the atomic stock engine (only place that changes quantities)
    reservations.py  reserve / cancel / fulfil + idempotency
    transfers.py     atomic warehouse transfers
    movements.py     IN / OUT / ADJUSTMENT
    alerts.py        low-stock alerts
tests/               38 pytest tests
scripts/             seed.py, concurrency_demo.py
docs/                ARCHITECTURE.md, DATABASE.md, openapi.json
postman/             Postman collection
data/                sample_data.json
```

## 8. Known limitations

No authentication; schema created via `create_all` (no migrations); one order line is served from a single warehouse;
reservations don't auto-expire; alerts are stored/logged but not pushed by email/webhook. See `docs/ARCHITECTURE.md`.

## 9. Team

_Team name:_ ………  ·  _Members:_ ………  ·  _University:_ UET Lahore

License: MIT
