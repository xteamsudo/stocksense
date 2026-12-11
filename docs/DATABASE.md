# Database design

Works on **PostgreSQL 16** (recommended) and **SQLite** (zero-setup). Tables are created automatically at
startup (`Base.metadata.create_all`; on PostgreSQL guarded by an advisory lock so several workers can start together).

## ER diagram

```mermaid
erDiagram
    PRODUCTS ||--o{ STOCK_LEVELS : "stocked as"
    WAREHOUSES ||--o{ STOCK_LEVELS : "holds"
    PRODUCTS ||--o{ STOCK_MOVEMENTS : "ledger"
    WAREHOUSES ||--o{ STOCK_MOVEMENTS : "ledger"
    PRODUCTS ||--o{ TRANSFERS : "moved"
    WAREHOUSES ||--o{ TRANSFERS : "from / to"
    TRANSFERS ||--o{ STOCK_MOVEMENTS : "produces 2 rows"
    RESERVATIONS ||--|{ RESERVATION_ITEMS : "lines"
    RESERVATIONS ||--o{ STOCK_MOVEMENTS : "RESERVE / RELEASE / SHIPMENT"
    PRODUCTS ||--o{ RESERVATION_ITEMS : ""
    WAREHOUSES ||--o{ RESERVATION_ITEMS : ""
    PRODUCTS ||--o{ ALERTS : ""
    WAREHOUSES ||--o{ ALERTS : ""

    PRODUCTS {
        int id PK
        string sku UK
        string name
        text description
        int low_stock_threshold "CHECK >= 0"
        datetime created_at
    }
    WAREHOUSES {
        int id PK
        string code UK
        string name
        string location
        datetime created_at
    }
    STOCK_LEVELS {
        int id PK
        int product_id FK
        int warehouse_id FK
        int on_hand "CHECK >= 0"
        int reserved "CHECK >= 0 AND <= on_hand"
        datetime updated_at
    }
    STOCK_MOVEMENTS {
        int id PK
        int product_id FK
        int warehouse_id FK
        enum type "IN OUT ADJUSTMENT TRANSFER_IN TRANSFER_OUT RESERVE RELEASE SHIPMENT"
        int on_hand_delta
        int reserved_delta
        int on_hand_after
        int reserved_after
        string reference
        string reason
        int transfer_id FK
        int reservation_id FK
        datetime created_at
    }
    RESERVATIONS {
        int id PK
        string order_ref UK
        enum status "RESERVED CANCELLED FULFILLED"
        string idempotency_key UK
        string request_hash
        datetime created_at
        datetime updated_at
    }
    RESERVATION_ITEMS {
        int id PK
        int reservation_id FK
        int product_id FK
        int warehouse_id FK
        int quantity "CHECK > 0"
    }
    TRANSFERS {
        int id PK
        int product_id FK
        int from_warehouse_id FK
        int to_warehouse_id FK
        int quantity "CHECK > 0"
        string note
        datetime created_at
    }
    ALERTS {
        int id PK
        int product_id FK
        int warehouse_id FK
        enum status "OPEN RESOLVED"
        int available
        int threshold
        datetime created_at
        datetime resolved_at
    }
```

## Key ideas

| Concept | Meaning |
|---|---|
| `on_hand` | Physical units in that warehouse |
| `reserved` | Units promised to open (not yet shipped/cancelled) orders |
| `available` | `on_hand - reserved` — what can still be sold or transferred (computed, never stored) |

* **One row per (product, warehouse)** in `stock_levels` (`UNIQUE(product_id, warehouse_id)`), so a lookup is a single index hit.
* **Database-level safety net.** `CHECK (on_hand >= 0)`, `CHECK (reserved >= 0)` and `CHECK (reserved <= on_hand)`
  mean that even a bug in application code can never make stock negative or over-reserved — the database refuses the write.
* **`stock_movements` is an append-only ledger.** Every change to a stock level writes exactly one row with the
  signed deltas and the resulting balances. Because of this the following invariant always holds (and is asserted in
  `tests/test_concurrency.py::test_ledger_always_matches_stock_levels`):

  ```
  stock_levels.on_hand  == SUM(stock_movements.on_hand_delta)   per (product, warehouse)
  stock_levels.reserved == SUM(stock_movements.reserved_delta)  per (product, warehouse)
  ```

### What each movement type does

| Type | `on_hand_delta` | `reserved_delta` | Created by |
|---|---|---|---|
| `IN` | +q | 0 | `POST /movements` |
| `OUT` | −q | 0 | `POST /movements` (only *available* units can leave) |
| `ADJUSTMENT` | ±q | 0 | `POST /movements` (reason required) |
| `TRANSFER_OUT` / `TRANSFER_IN` | −q / +q | 0 | `POST /transfers` (always a pair, same `transfer_id`) |
| `RESERVE` | 0 | +q | order placed |
| `RELEASE` | 0 | −q | order cancelled |
| `SHIPMENT` | −q | −q | order fulfilled |

### Example: one order's life in the ledger

| # | type | on_hand Δ | reserved Δ | on_hand after | reserved after |
|---|---|---|---|---|---|
| 1 | IN | +100 | 0 | 100 | 0 |
| 2 | RESERVE (order ORD-1, qty 30) | 0 | +30 | 100 | 30 |
| 3 | SHIPMENT (ORD-1 fulfilled) | −30 | −30 | 70 | 0 |
| 4 | TRANSFER_OUT (to another warehouse, 25) | −25 | 0 | 45 | 0 |

### Indexes
`products.sku`, `warehouses.code`, `reservations.order_ref`, `reservations.idempotency_key` (unique);
`stock_levels(product_id, warehouse_id)` (unique); `stock_movements(product_id, warehouse_id)`, `stock_movements.type`,
`stock_movements.created_at`, `reservations.status`, `alerts.status` and all foreign keys.
