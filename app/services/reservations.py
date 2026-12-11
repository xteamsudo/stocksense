"""Order reservations: reserve on placement, release on cancel, ship on fulfil.

* All-or-nothing: a multi-item order either reserves every line or none (one transaction).
* Retry-safe: an optional Idempotency-Key makes POST safe to repeat (network retries).
* Cancel / fulfil use an atomic status transition (UPDATE ... WHERE status='RESERVED'),
  so two simultaneous cancels (or cancel + fulfil) cannot both release/ship the stock.
"""
import hashlib
import json

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError
from app.models import Reservation, ReservationItem, ReservationStatus, utcnow
from app.schemas import ReservationCreate
from app.services import stock
from app.services.common import get_product_or_404, get_warehouse_or_404, transactional


def _request_hash(data: ReservationCreate) -> str:
    canonical = json.dumps(
        {
            "order_ref": data.order_ref,
            "items": sorted([i.product_id, i.warehouse_id or 0, i.quantity] for i in data.items),
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _replay(existing: Reservation, req_hash: str) -> Reservation:
    if existing.request_hash != req_hash:
        raise ConflictError(
            "This Idempotency-Key was already used with a different request body",
            code="IDEMPOTENCY_KEY_REUSED",
        )
    return existing


def _find_by_key(db: Session, key: str) -> Reservation | None:
    return db.scalar(
        select(Reservation).where(Reservation.idempotency_key == key)
        .execution_options(populate_existing=True)
    )


@transactional
def create_reservation(
    db: Session, data: ReservationCreate, idempotency_key: str | None = None
) -> tuple[Reservation, bool]:
    """Returns (reservation, replayed). replayed=True means an earlier identical request
    (same Idempotency-Key) was returned instead of reserving stock a second time."""
    req_hash = _request_hash(data)

    if idempotency_key:
        existing = _find_by_key(db, idempotency_key)
        if existing:
            return _replay(existing, req_hash), True

    # Validate references + merge duplicate lines (same product & warehouse).
    merged: dict[tuple[int, int | None], int] = {}
    for item in data.items:
        get_product_or_404(db, item.product_id)
        if item.warehouse_id is not None:
            get_warehouse_or_404(db, item.warehouse_id)
        key = (item.product_id, item.warehouse_id)
        merged[key] = merged.get(key, 0) + item.quantity

    reservation = Reservation(
        order_ref=data.order_ref, idempotency_key=idempotency_key, request_hash=req_hash
    )
    db.add(reservation)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if idempotency_key:  # a concurrent request with the same key won the race
            existing = _find_by_key(db, idempotency_key)
            if existing:
                return _replay(existing, req_hash), True
        raise ConflictError(
            f"An order with order_ref '{data.order_ref}' already exists",
            code="ORDER_ALREADY_EXISTS",
        )

    # Deterministic lock order (product, warehouse) -> concurrent multi-item orders can't deadlock.
    for (product_id, warehouse_id), qty in sorted(merged.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
        refs = {"reservation_id": reservation.id, "reference": data.order_ref}
        if warehouse_id is None:
            movement = stock.reserve_any_warehouse(db, product_id, qty, **refs)
            warehouse_id = movement.warehouse_id
        else:
            stock.reserve(db, product_id, warehouse_id, qty, **refs)
        reservation.items.append(
            ReservationItem(product_id=product_id, warehouse_id=warehouse_id, quantity=qty)
        )
    return reservation, False


def get_reservation(db: Session, reservation_id: int) -> Reservation:
    obj = db.get(Reservation, reservation_id)
    if obj is None:
        raise NotFoundError(f"Reservation {reservation_id} not found")
    return obj


def _transition(db: Session, reservation_id: int, new_status: ReservationStatus) -> Reservation:
    """Atomically move RESERVED -> new_status. Exactly one concurrent caller can win."""
    result = db.execute(
        update(Reservation)
        .where(Reservation.id == reservation_id, Reservation.status == ReservationStatus.RESERVED)
        .values(status=new_status, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    reservation = db.get(Reservation, reservation_id, populate_existing=True)
    if reservation is None:
        raise NotFoundError(f"Reservation {reservation_id} not found")
    if result.rowcount != 1:
        raise ConflictError(
            f"Reservation {reservation_id} is already {reservation.status.value}; "
            f"only RESERVED reservations can be changed",
            code="INVALID_STATE", current_status=reservation.status.value,
        )
    return reservation


@transactional
def cancel_reservation(db: Session, reservation_id: int) -> Reservation:
    reservation = _transition(db, reservation_id, ReservationStatus.CANCELLED)
    for item in sorted(reservation.items, key=lambda i: (i.product_id, i.warehouse_id)):
        stock.release(db, item.product_id, item.warehouse_id, item.quantity,
                      reservation_id=reservation.id, reference=reservation.order_ref,
                      reason="Order cancelled")
    return reservation


@transactional
def fulfill_reservation(db: Session, reservation_id: int) -> Reservation:
    reservation = _transition(db, reservation_id, ReservationStatus.FULFILLED)
    for item in sorted(reservation.items, key=lambda i: (i.product_id, i.warehouse_id)):
        stock.ship(db, item.product_id, item.warehouse_id, item.quantity,
                   reservation_id=reservation.id, reference=reservation.order_ref,
                   reason="Order fulfilled")
    return reservation
