# Architecture

## Layers

```mermaid
flowchart LR
    C[Client / Postman / curl] --> R[Routers<br/>app/routers/*<br/>HTTP + validation]
    R --> S[Services<br/>app/services/*<br/>business rules + transactions]
    S --> E[Stock engine<br/>app/services/stock.py<br/>atomic guarded UPDATEs]
    E --> DB[(PostgreSQL / SQLite)]
    S --> A[Alerts<br/>app/services/alerts.py]
    A --> DB
```

| Layer | Responsibility |
|---|---|
| `routers/` | HTTP only: parse/validate (Pydantic), call a service, shape the response |
| `schemas.py` | Request/response contracts (they also generate the Swagger docs) |
| `services/` | Business logic. Each public service call is **one transaction** (`@transactional`): commit on success, roll back everything on any error |
| `services/stock.py` | The *only* code that changes quantities. Every change = one atomic guarded SQL statement + one ledger row + alert re-check |
| `models.py` | Tables, constraints, enums |
| `errors.py` | Domain errors → consistent JSON `{"error": {"code", "message", ...}}` |

## How overselling is prevented

The classic bug is a **check-then-act race**:

```
Two buyers, 1 unit left (available = 1)
T1: SELECT available  -> 1        T2: SELECT available -> 1      <- both see "1"
T1: reserved = reserved + 1       T2: reserved = reserved + 1    <- reserved = 2, on_hand = 1  (OVERSOLD)
```

StockSense never reads-then-checks-in-Python. The rule is part of the write itself:

```sql
UPDATE stock_levels
   SET reserved = reserved + :qty
 WHERE product_id = :p AND warehouse_id = :w
   AND on_hand - reserved >= :qty;      -- guard evaluated atomically with the update
-- rows_updated == 1  -> success      rows_updated == 0 -> 409 INSUFFICIENT_STOCK
```

* **PostgreSQL:** `UPDATE` takes a row lock. A second transaction targeting the same row waits, then re-evaluates the
  `WHERE` clause against the *new* row version, so the guard fails and 0 rows are updated.
* **SQLite:** writers are serialised by the database write lock (WAL mode + 60 s busy timeout), so the same result holds.
* **Safety net:** `CHECK (reserved <= on_hand)` etc. on the table would reject any bad write even if the guard had a bug.

The same pattern is used for every quantity change:

| Operation | Guard (`WHERE ...`) |
|---|---|
| reserve | `on_hand - reserved >= qty` |
| OUT / negative adjustment / transfer-out | `on_hand - reserved >= qty` (reserved units are protected) |
| release | `reserved >= qty` |
| ship (fulfil) | `reserved >= qty` |
| IN / positive adjustment / transfer-in | none (adding stock cannot violate anything) |

## Concurrency scenarios that are handled (and tested)

| Scenario | Mechanism | Test |
|---|---|---|
| 50 buyers race for 10 units | guarded UPDATE | `test_50_buyers_for_10_units_only_10_succeed` |
| Mixed order sizes never exceed stock | guarded UPDATE | `test_mixed_quantities_never_exceed_stock` |
| Reservation vs. manual OUT at once | same guard on both | `test_reservation_vs_manual_out_race` |
| Same order cancelled 10× at once | atomic status transition `UPDATE ... WHERE status='RESERVED'`; only 1 row can match | `test_concurrent_cancel_releases_only_once` |
| Cancel and fulfil at the same moment | same transition | `test_concurrent_cancel_and_fulfil_only_one_wins` |
| Same `Idempotency-Key` sent 15× in parallel | `UNIQUE(idempotency_key)`; losers re-read the winner | `test_same_idempotency_key_in_parallel_creates_one_order` |
| Opposite transfers A→B and B→A at once | rows always touched in ascending warehouse-id order → no deadlock | `test_opposite_transfers_do_not_deadlock_and_conserve_stock` |
| Parallel transfers cannot overdraw source | guarded UPDATE | `test_concurrent_transfers_cannot_overdraw_source` |
| Whole thing through HTTP | all of the above end-to-end | `test_http_level_overselling_prevention` |
| Ledger always equals stock levels | every change writes one ledger row in the same transaction | `test_ledger_always_matches_stock_levels` |

Run the same experiment live against a running server: `python scripts/concurrency_demo.py`.

## Reservation flow

```mermaid
sequenceDiagram
    participant Client
    participant API as POST /reservations
    participant DB
    Client->>API: order_ref, items[], Idempotency-Key?
    API->>DB: key already used? (replay or 409 if body differs)
    API->>DB: INSERT reservation (UNIQUE order_ref / key)
    loop each line, sorted by (product, warehouse)
        API->>DB: UPDATE stock_levels SET reserved = reserved + q WHERE ... AND available >= q
        alt 0 rows updated
            API-->>DB: ROLLBACK (nothing reserved for ANY line)
            API-->>Client: 409 INSUFFICIENT_STOCK
        end
        API->>DB: INSERT ledger row (RESERVE) + low-stock check
    end
    API->>DB: COMMIT
    API-->>Client: 201 RESERVED
```

* **All-or-nothing:** a 5-line order either reserves all 5 lines or none (single transaction).
* **Warehouse optional per line:** if omitted, the warehouse with the most available stock that can cover the *whole*
  line is chosen (each attempt is itself an atomic guarded update).
* **Retry-safe:** same `Idempotency-Key` + same body → original reservation returned (HTTP 200,
  `Idempotent-Replayed: true`), stock untouched. Same key + different body → `409 IDEMPOTENCY_KEY_REUSED`.
  A *failed* request does not burn the key, so a client may retry after restocking.
* **Cancel** releases the reserved units; **fulfil** converts them into a `SHIPMENT` (on_hand and reserved both drop).
  Both are guarded by an atomic `RESERVED → CANCELLED/FULFILLED` transition, so stock can never be released/shipped twice.

## Transfers

`POST /transfers` = remove from source (guarded, only *available* units) + add to destination + 2 ledger rows
(`TRANSFER_OUT`, `TRANSFER_IN`, same `transfer_id`) in **one transaction**. If the source lacks stock, nothing changes.
Total stock across warehouses is therefore never created or destroyed by a transfer.

## Low-stock alerts

After every quantity change the engine compares `available` with the product's `low_stock_threshold`:
below/equal → an `OPEN` alert is created (or updated), logged as a warning, and visible at `GET /alerts`;
back above → alert becomes `RESOLVED`. Changing a product's threshold re-evaluates its locations.
`GET /stock/low-stock` is a live (non-stored) view of the same condition.

## Error model

```json
{ "error": { "code": "INSUFFICIENT_STOCK", "message": "Insufficient stock: product 1 in warehouse 1 has 115 available, 9999 requested",
             "product_id": 1, "warehouse_id": 1, "available": 115, "requested": 9999 } }
```

| HTTP | code examples |
|---|---|
| 404 | `NOT_FOUND` |
| 409 | `INSUFFICIENT_STOCK`, `DUPLICATE_SKU`, `DUPLICATE_CODE`, `ORDER_ALREADY_EXISTS`, `INVALID_STATE`, `IDEMPOTENCY_KEY_REUSED`, `HAS_HISTORY` |
| 422 | `VALIDATION_ERROR` (with per-field `details`) |

## Trade-offs & limitations (honest list)

* No authentication/authorisation (out of scope for the brief).
* Schema is created with `create_all` instead of migrations (Alembic would be the next step for production).
* A reservation line is served from **one** warehouse (no automatic splitting of one line across warehouses).
* Reservations do not expire automatically (a TTL job would be a natural extension).
* Alerts are stored + logged + queryable; there is no outbound email/webhook delivery.
