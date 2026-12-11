from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import ConflictError
from app.models import StockLevel, StockMovement, Warehouse
from app.routers.deps import Pagination
from app.schemas import Page, WarehouseCreate, WarehouseOut, WarehouseUpdate
from app.services.common import get_warehouse_or_404, paginate

router = APIRouter(prefix="/warehouses", tags=["Warehouses"])


@router.post("", response_model=WarehouseOut, status_code=status.HTTP_201_CREATED,
             summary="Create a warehouse")
def create_warehouse(data: WarehouseCreate, db: Session = Depends(get_db)):
    if db.scalar(select(Warehouse.id).where(func.lower(Warehouse.code) == data.code.lower())):
        raise ConflictError(f"A warehouse with code '{data.code}' already exists", code="DUPLICATE_CODE")
    wh = Warehouse(**data.model_dump())
    db.add(wh)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(f"A warehouse with code '{data.code}' already exists", code="DUPLICATE_CODE")
    return wh


@router.get("", response_model=Page[WarehouseOut], summary="List / search warehouses")
def list_warehouses(
    q: str | None = Query(None, description="Search in code, name or location"),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    filters = []
    if q:
        like = f"%{q.strip()}%"
        filters.append(or_(Warehouse.code.ilike(like), Warehouse.name.ilike(like),
                           Warehouse.location.ilike(like)))
    items, total = paginate(db, Warehouse, filters, [Warehouse.id], page.limit, page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{warehouse_id}", response_model=WarehouseOut, summary="Get a warehouse")
def get_warehouse(warehouse_id: int, db: Session = Depends(get_db)):
    return get_warehouse_or_404(db, warehouse_id)


@router.patch("/{warehouse_id}", response_model=WarehouseOut, summary="Update a warehouse")
def update_warehouse(warehouse_id: int, data: WarehouseUpdate, db: Session = Depends(get_db)):
    wh = get_warehouse_or_404(db, warehouse_id)
    for k, v in data.model_dump(exclude_unset=True).items():
        if v is None and k != "location":
            continue
        setattr(wh, k, v)
    db.commit()
    return wh


@router.delete("/{warehouse_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Delete a warehouse (only if it has no stock history)")
def delete_warehouse(warehouse_id: int, db: Session = Depends(get_db)):
    wh = get_warehouse_or_404(db, warehouse_id)
    if db.scalar(select(StockMovement.id).where(StockMovement.warehouse_id == warehouse_id).limit(1)):
        raise ConflictError("Warehouse has stock history and cannot be deleted", code="HAS_HISTORY")
    for level in db.scalars(select(StockLevel).where(StockLevel.warehouse_id == warehouse_id)).all():
        db.delete(level)
    db.delete(wh)
    db.commit()
