from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Product, StockLevel
from app.routers.deps import Pagination
from app.schemas import Page, StockLevelOut, StockSummaryOut
from app.services import stock as stock_service
from app.errors import NotFoundError
from app.services.common import get_product_or_404, get_warehouse_or_404, paginate

router = APIRouter(prefix="/stock", tags=["Stock levels"])


@router.get("", response_model=Page[StockLevelOut],
            summary="Stock levels per product & warehouse (filterable)")
def list_stock(
    product_id: int | None = Query(None),
    warehouse_id: int | None = Query(None),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    filters = []
    if product_id is not None:
        filters.append(StockLevel.product_id == product_id)
    if warehouse_id is not None:
        filters.append(StockLevel.warehouse_id == warehouse_id)
    items, total = paginate(db, StockLevel, filters,
                            [StockLevel.product_id, StockLevel.warehouse_id], page.limit, page.offset)
    return Page(items=[StockLevelOut.from_level(i) for i in items], total=total,
                limit=page.limit, offset=page.offset)


# NOTE: must be declared before "/{product_id}" so "low-stock" is not parsed as an id.
@router.get("/low-stock", response_model=list[StockLevelOut],
            summary="Live view: every location where available <= the product's threshold")
def low_stock(db: Session = Depends(get_db)):
    levels = db.scalars(
        select(StockLevel).join(Product, Product.id == StockLevel.product_id)
        .where(StockLevel.on_hand - StockLevel.reserved <= Product.low_stock_threshold)
        .order_by(StockLevel.product_id, StockLevel.warehouse_id)
    ).all()
    return [StockLevelOut.from_level(lv) for lv in levels]


@router.get("/{product_id}", response_model=StockSummaryOut,
            summary="Stock of one product across all warehouses (with totals)")
def product_stock(product_id: int, db: Session = Depends(get_db)):
    product = get_product_or_404(db, product_id)
    levels = db.scalars(
        select(StockLevel).where(StockLevel.product_id == product_id).order_by(StockLevel.warehouse_id)
    ).all()
    return StockSummaryOut(
        product_id=product.id, sku=product.sku, name=product.name,
        total_on_hand=sum(lv.on_hand for lv in levels),
        total_reserved=sum(lv.reserved for lv in levels),
        total_available=sum(lv.available for lv in levels),
        locations=[StockLevelOut.from_level(lv) for lv in levels],
    )


@router.get("/{product_id}/{warehouse_id}", response_model=StockLevelOut,
            summary="Stock of one product in one warehouse")
def product_warehouse_stock(product_id: int, warehouse_id: int, db: Session = Depends(get_db)):
    get_product_or_404(db, product_id)
    get_warehouse_or_404(db, warehouse_id)
    level = stock_service.get_level(db, product_id, warehouse_id)
    if level is None:
        raise NotFoundError("No stock record for this product in this warehouse (quantity is 0)")
    return StockLevelOut.from_level(level)
