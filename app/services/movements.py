"""Manual stock movements: incoming, outgoing and adjustments."""
from sqlalchemy.orm import Session

from app.models import MovementType, StockMovement
from app.schemas import MovementCreate
from app.services import stock
from app.services.common import get_product_or_404, get_warehouse_or_404, transactional


@transactional
def create_movement(db: Session, data: MovementCreate) -> StockMovement:
    get_product_or_404(db, data.product_id)
    get_warehouse_or_404(db, data.warehouse_id)
    refs = {"reference": data.reference, "reason": data.reason}

    if data.type == MovementType.IN:
        return stock.receive(db, data.product_id, data.warehouse_id, data.quantity,
                             MovementType.IN, **refs)
    if data.type == MovementType.OUT:
        return stock.remove(db, data.product_id, data.warehouse_id, data.quantity,
                            MovementType.OUT, **refs)
    # ADJUSTMENT: quantity is a signed delta
    if data.quantity > 0:
        return stock.receive(db, data.product_id, data.warehouse_id, data.quantity,
                             MovementType.ADJUSTMENT, **refs)
    return stock.remove(db, data.product_id, data.warehouse_id, -data.quantity,
                        MovementType.ADJUSTMENT, **refs)
