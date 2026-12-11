"""Warehouse-to-warehouse transfers (atomic: both sides change, or neither does)."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NotFoundError, ValidationFailure
from app.models import MovementType, Transfer
from app.schemas import TransferCreate
from app.services import stock
from app.services.common import get_product_or_404, get_warehouse_or_404, transactional


@transactional
def create_transfer(db: Session, data: TransferCreate) -> Transfer:
    if data.from_warehouse_id == data.to_warehouse_id:
        raise ValidationFailure("Source and destination warehouse must be different")
    get_product_or_404(db, data.product_id)
    get_warehouse_or_404(db, data.from_warehouse_id)
    get_warehouse_or_404(db, data.to_warehouse_id)

    # Always touch the two rows in ascending warehouse-id order. Two opposite transfers
    # (A->B and B->A at the same time) therefore lock in the same order -> no deadlock.
    for wid in sorted({data.from_warehouse_id, data.to_warehouse_id}):
        stock.ensure_level(db, data.product_id, wid)

    transfer = Transfer(
        product_id=data.product_id, from_warehouse_id=data.from_warehouse_id,
        to_warehouse_id=data.to_warehouse_id, quantity=data.quantity, note=data.note,
    )
    db.add(transfer)
    db.flush()

    refs = {"transfer_id": transfer.id, "reference": f"TRANSFER-{transfer.id}", "reason": data.note}
    steps = sorted(
        [(data.from_warehouse_id, "out"), (data.to_warehouse_id, "in")], key=lambda s: s[0]
    )
    for wid, direction in steps:
        if direction == "out":
            # raises InsufficientStockError (-> whole transaction rolled back) if not enough available
            stock.remove(db, data.product_id, wid, data.quantity, MovementType.TRANSFER_OUT, **refs)
        else:
            stock.receive(db, data.product_id, wid, data.quantity, MovementType.TRANSFER_IN, **refs)
    return transfer


def get_transfer(db: Session, transfer_id: int) -> Transfer:
    obj = db.scalar(select(Transfer).where(Transfer.id == transfer_id))
    if obj is None:
        raise NotFoundError(f"Transfer {transfer_id} not found")
    return obj
