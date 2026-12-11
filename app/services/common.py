"""Shared helpers for the service layer."""
import functools

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import NotFoundError
from app.models import Product, Warehouse


def transactional(fn):
    """Unit of work: commit if the service call succeeds, roll everything back if not.
    This is what makes multi-step operations (multi-item orders, transfers) all-or-nothing."""

    @functools.wraps(fn)
    def wrapper(db: Session, *args, **kwargs):
        try:
            result = fn(db, *args, **kwargs)
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise

    return wrapper


def get_product_or_404(db: Session, product_id: int) -> Product:
    obj = db.get(Product, product_id)
    if obj is None:
        raise NotFoundError(f"Product {product_id} not found")
    return obj


def get_warehouse_or_404(db: Session, warehouse_id: int) -> Warehouse:
    obj = db.get(Warehouse, warehouse_id)
    if obj is None:
        raise NotFoundError(f"Warehouse {warehouse_id} not found")
    return obj


def paginate(db: Session, model, filters: list, order_by: list, limit: int, offset: int):
    total = db.scalar(select(func.count()).select_from(model).where(*filters)) or 0
    items = db.scalars(
        select(model).where(*filters).order_by(*order_by).limit(limit).offset(offset)
    ).all()
    return items, total
