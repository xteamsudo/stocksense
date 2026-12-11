from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Transfer
from app.routers.deps import Pagination
from app.schemas import Page, TransferCreate, TransferOut
from app.services import transfers as svc
from app.services.common import paginate

router = APIRouter(prefix="/transfers", tags=["Warehouse transfers"])


@router.post("", response_model=TransferOut, status_code=status.HTTP_201_CREATED,
             summary="Move stock between two warehouses (atomic)")
def create_transfer(data: TransferCreate, db: Session = Depends(get_db)):
    return svc.create_transfer(db, data)


@router.get("", response_model=Page[TransferOut], summary="List transfers")
def list_transfers(
    product_id: int | None = Query(None),
    warehouse_id: int | None = Query(None, description="Matches source OR destination"),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    from sqlalchemy import or_

    filters = []
    if product_id is not None:
        filters.append(Transfer.product_id == product_id)
    if warehouse_id is not None:
        filters.append(or_(Transfer.from_warehouse_id == warehouse_id,
                           Transfer.to_warehouse_id == warehouse_id))
    items, total = paginate(db, Transfer, filters, [Transfer.id.desc()], page.limit, page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{transfer_id}", response_model=TransferOut, summary="Get a transfer")
def get_transfer(transfer_id: int, db: Session = Depends(get_db)):
    return svc.get_transfer(db, transfer_id)
