"""Core stock engine - the ONLY place that changes quantities.

Overselling prevention (the heart of the project)
-------------------------------------------------
Every change is ONE atomic SQL statement with the business rule inside the WHERE clause:

    UPDATE stock_levels
       SET reserved = reserved + :qty
     WHERE product_id = :p AND warehouse_id = :w
       AND on_hand - reserved >= :qty          -- <- the guard

The database evaluates guard + update as a single atomic step while holding the row lock,
so two simultaneous requests can never both succeed on the last units: the second one
sees the already-updated row, the guard fails, 0 rows are updated -> we answer 409.
There is no "read, check in Python, then write" gap (the classic race condition).
CHECK constraints on the table are a second safety net.
"""
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.errors import InsufficientStockError
from app.models import MovementType, StockLevel, StockMovement, utcnow
from app.services import alerts


# ---------------------------------------------------------------- low-level helpers
def get_level(db: Session, product_id: int, warehouse_id: int) -> StockLevel | None:
    return db.scalar(
        select(StockLevel)
        .where(StockLevel.product_id == product_id, StockLevel.warehouse_id == warehouse_id)
        .execution_options(populate_existing=True)
    )


def ensure_level(db: Session, product_id: int, warehouse_id: int) -> None:
    """Create the (product, warehouse) row if missing. Race-safe via ON CONFLICT DO NOTHING."""
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(
        insert(StockLevel)
        .values(product_id=product_id, warehouse_id=warehouse_id, on_hand=0, reserved=0,
                updated_at=utcnow())
        .on_conflict_do_nothing(index_elements=["product_id", "warehouse_id"])
    )


def _atomic_update(db: Session, product_id: int, warehouse_id: int,
                   d_on_hand: int, d_reserved: int, *guards) -> bool:
    stmt = (
        update(StockLevel)
        .where(StockLevel.product_id == product_id, StockLevel.warehouse_id == warehouse_id, *guards)
        .values(
            on_hand=StockLevel.on_hand + d_on_hand,
            reserved=StockLevel.reserved + d_reserved,
            updated_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    return db.execute(stmt).rowcount == 1


def _insufficient(db: Session, product_id: int, warehouse_id: int, requested: int):
    level = get_level(db, product_id, warehouse_id)
    available = level.available if level else 0
    return InsufficientStockError(
        f"Insufficient stock: product {product_id} in warehouse {warehouse_id} "
        f"has {available} available, {requested} requested",
        product_id=product_id, warehouse_id=warehouse_id,
        available=available, requested=requested,
    )


def _log(db: Session, product_id: int, warehouse_id: int, mtype: MovementType,
         d_on_hand: int, d_reserved: int, **refs) -> StockMovement:
    """Write the ledger row + re-evaluate low-stock alert, using the post-update state."""
    level = get_level(db, product_id, warehouse_id)
    movement = StockMovement(
        product_id=product_id, warehouse_id=warehouse_id, type=mtype,
        on_hand_delta=d_on_hand, reserved_delta=d_reserved,
        on_hand_after=level.on_hand, reserved_after=level.reserved, **refs,
    )
    db.add(movement)
    alerts.evaluate(db, level)
    return movement


# ---------------------------------------------------------------- public operations
def receive(db: Session, product_id: int, warehouse_id: int, qty: int,
            mtype: MovementType = MovementType.IN, **refs) -> StockMovement:
    """Add stock (IN, positive ADJUSTMENT, TRANSFER_IN). Never fails on quantity."""
    ensure_level(db, product_id, warehouse_id)
    _atomic_update(db, product_id, warehouse_id, +qty, 0)
    return _log(db, product_id, warehouse_id, mtype, +qty, 0, **refs)


def remove(db: Session, product_id: int, warehouse_id: int, qty: int,
           mtype: MovementType = MovementType.OUT, **refs) -> StockMovement:
    """Remove stock (OUT, negative ADJUSTMENT, TRANSFER_OUT). Only *available* stock can leave:
    units reserved for orders are protected."""
    ok = _atomic_update(
        db, product_id, warehouse_id, -qty, 0,
        StockLevel.on_hand - StockLevel.reserved >= qty,
    )
    if not ok:
        raise _insufficient(db, product_id, warehouse_id, qty)
    return _log(db, product_id, warehouse_id, mtype, -qty, 0, **refs)


def reserve(db: Session, product_id: int, warehouse_id: int, qty: int, **refs) -> StockMovement:
    ok = _atomic_update(
        db, product_id, warehouse_id, 0, +qty,
        StockLevel.on_hand - StockLevel.reserved >= qty,
    )
    if not ok:
        raise _insufficient(db, product_id, warehouse_id, qty)
    return _log(db, product_id, warehouse_id, MovementType.RESERVE, 0, +qty, **refs)


def reserve_any_warehouse(db: Session, product_id: int, qty: int, **refs) -> StockMovement:
    """Warehouse not specified: try warehouses (most available stock first) until one can
    cover the whole quantity. Each attempt is itself atomic, so this is race-safe too."""
    candidates = db.scalars(
        select(StockLevel.warehouse_id)
        .where(StockLevel.product_id == product_id, StockLevel.on_hand - StockLevel.reserved >= qty)
        .order_by((StockLevel.on_hand - StockLevel.reserved).desc(), StockLevel.warehouse_id)
    ).all()
    for wid in candidates:
        if _atomic_update(db, product_id, wid, 0, +qty,
                          StockLevel.on_hand - StockLevel.reserved >= qty):
            return _log(db, product_id, wid, MovementType.RESERVE, 0, +qty, **refs)
    total = sum(
        lvl.available for lvl in db.scalars(
            select(StockLevel).where(StockLevel.product_id == product_id)
            .execution_options(populate_existing=True)
        ).all()
    )
    raise InsufficientStockError(
        f"Insufficient stock: no single warehouse has {qty} available of product {product_id} "
        f"(total available across all warehouses: {total})",
        product_id=product_id, available=total, requested=qty,
    )


def release(db: Session, product_id: int, warehouse_id: int, qty: int, **refs) -> StockMovement:
    ok = _atomic_update(db, product_id, warehouse_id, 0, -qty, StockLevel.reserved >= qty)
    if not ok:  # would mean data corruption; never expected
        raise _insufficient(db, product_id, warehouse_id, qty)
    return _log(db, product_id, warehouse_id, MovementType.RELEASE, 0, -qty, **refs)


def ship(db: Session, product_id: int, warehouse_id: int, qty: int, **refs) -> StockMovement:
    """Fulfil a reservation: the reserved units physically leave the warehouse."""
    ok = _atomic_update(db, product_id, warehouse_id, -qty, -qty, StockLevel.reserved >= qty)
    if not ok:
        raise _insufficient(db, product_id, warehouse_id, qty)
    return _log(db, product_id, warehouse_id, MovementType.SHIPMENT, -qty, -qty, **refs)
