from datetime import datetime

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import NotFoundError
from app.models import MovementType, StockMovement
from app.routers.deps import Pagination
from app.schemas import MovementCreate, MovementOut, Page
from app.services import movements as movement_service
from app.services.common import paginate

router = APIRouter(prefix="/movements", tags=["Stock movements"])


@router.post("", response_model=MovementOut, status_code=status.HTTP_201_CREATED,
             summary="Record incoming stock, outgoing stock or an adjustment")
def create_movement(data: MovementCreate, db: Session = Depends(get_db)):
    return movement_service.create_movement(db, data)


@router.get("", response_model=Page[MovementOut], summary="Movement history (ledger), newest first")
def list_movements(
    product_id: int | None = Query(None),
    warehouse_id: int | None = Query(None),
    type: MovementType | None = Query(None),
    reference: str | None = Query(None, description="e.g. an order_ref or TRANSFER-<id>"),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    filters = []
    if product_id is not None:
        filters.append(StockMovement.product_id == product_id)
    if warehouse_id is not None:
        filters.append(StockMovement.warehouse_id == warehouse_id)
    if type is not None:
        filters.append(StockMovement.type == type)
    if reference:
        filters.append(StockMovement.reference == reference)
    if date_from:
        filters.append(StockMovement.created_at >= date_from)
    if date_to:
        filters.append(StockMovement.created_at <= date_to)
    items, total = paginate(db, StockMovement, filters,
                            [StockMovement.id.desc()], page.limit, page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{movement_id}", response_model=MovementOut, summary="Get one movement")
def get_movement(movement_id: int, db: Session = Depends(get_db)):
    obj = db.get(StockMovement, movement_id)
    if obj is None:
        raise NotFoundError(f"Movement {movement_id} not found")
    return obj
