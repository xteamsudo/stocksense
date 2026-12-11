from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import ConflictError
from app.models import Product, StockLevel, StockMovement
from app.routers.deps import Pagination
from app.schemas import Page, ProductCreate, ProductOut, ProductUpdate
from app.services import alerts
from app.services.common import get_product_or_404, paginate

router = APIRouter(prefix="/products", tags=["Products"])


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED,
             summary="Create a product")
def create_product(data: ProductCreate, db: Session = Depends(get_db)):
    if db.scalar(select(Product.id).where(func.lower(Product.sku) == data.sku.lower())):
        raise ConflictError(f"A product with SKU '{data.sku}' already exists", code="DUPLICATE_SKU")
    product = Product(**data.model_dump())
    db.add(product)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(f"A product with SKU '{data.sku}' already exists", code="DUPLICATE_SKU")
    return product


@router.get("", response_model=Page[ProductOut], summary="List / search products")
def list_products(
    q: str | None = Query(None, description="Search in SKU or name"),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    filters = []
    if q:
        like = f"%{q.strip()}%"
        filters.append(or_(Product.name.ilike(like), Product.sku.ilike(like)))
    items, total = paginate(db, Product, filters, [Product.id], page.limit, page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{product_id}", response_model=ProductOut, summary="Get a product")
def get_product(product_id: int, db: Session = Depends(get_db)):
    return get_product_or_404(db, product_id)


@router.patch("/{product_id}", response_model=ProductOut, summary="Update a product")
def update_product(product_id: int, data: ProductUpdate, db: Session = Depends(get_db)):
    product = get_product_or_404(db, product_id)
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        if v is None and k != "description":
            continue
        setattr(product, k, v)
    if "low_stock_threshold" in changes:  # threshold changed -> re-check this product's alerts
        for level in db.scalars(select(StockLevel).where(StockLevel.product_id == product_id)).all():
            alerts.evaluate(db, level)
    db.commit()
    return product


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Delete a product (only if it has no stock history)")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    product = get_product_or_404(db, product_id)
    if db.scalar(select(StockMovement.id).where(StockMovement.product_id == product_id).limit(1)):
        raise ConflictError("Product has stock history and cannot be deleted", code="HAS_HISTORY")
    for level in db.scalars(select(StockLevel).where(StockLevel.product_id == product_id)).all():
        db.delete(level)
    db.delete(product)
    db.commit()
