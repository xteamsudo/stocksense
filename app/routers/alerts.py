from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Alert, AlertStatus
from app.routers.deps import Pagination
from app.schemas import AlertOut, Page
from app.services.common import paginate

router = APIRouter(prefix="/alerts", tags=["Low-stock alerts"])


@router.get("", response_model=Page[AlertOut],
            summary="Low-stock alerts (OPEN = still low, RESOLVED = restocked)")
def list_alerts(
    status_: AlertStatus | None = Query(None, alias="status"),
    product_id: int | None = Query(None),
    warehouse_id: int | None = Query(None),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    filters = []
    if status_ is not None:
        filters.append(Alert.status == status_)
    if product_id is not None:
        filters.append(Alert.product_id == product_id)
    if warehouse_id is not None:
        filters.append(Alert.warehouse_id == warehouse_id)
    items, total = paginate(db, Alert, filters, [Alert.id.desc()], page.limit, page.offset)
    return Page(items=[AlertOut.from_alert(a) for a in items], total=total,
                limit=page.limit, offset=page.offset)
