from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Reservation, ReservationStatus
from app.routers.deps import Pagination
from app.schemas import Page, ReservationCreate, ReservationOut
from app.services import reservations as svc
from app.services.common import paginate

router = APIRouter(prefix="/reservations", tags=["Order reservations"])


@router.post(
    "", response_model=ReservationOut, status_code=status.HTTP_201_CREATED,
    summary="Place an order: reserve stock (all-or-nothing)",
    description=(
        "Reserves stock for every line of the order in one transaction. If any line cannot be "
        "covered, **nothing** is reserved and `409 INSUFFICIENT_STOCK` is returned.\n\n"
        "Send an optional `Idempotency-Key` header to make retries safe: repeating the same "
        "request with the same key returns the original reservation (HTTP 200) instead of "
        "reserving stock twice."
    ),
)
def create_reservation(
    data: ReservationCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    db: Session = Depends(get_db),
):
    reservation, replayed = svc.create_reservation(db, data, idempotency_key)
    if replayed:
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
    return reservation


@router.get("", response_model=Page[ReservationOut], summary="List reservations")
def list_reservations(
    status_: ReservationStatus | None = Query(None, alias="status"),
    order_ref: str | None = Query(None),
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
):
    filters = []
    if status_ is not None:
        filters.append(Reservation.status == status_)
    if order_ref:
        filters.append(Reservation.order_ref == order_ref)
    items, total = paginate(db, Reservation, filters, [Reservation.id.desc()], page.limit, page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{reservation_id}", response_model=ReservationOut, summary="Get a reservation")
def get_reservation(reservation_id: int, db: Session = Depends(get_db)):
    return svc.get_reservation(db, reservation_id)


@router.post("/{reservation_id}/cancel", response_model=ReservationOut,
             summary="Cancel an order: release its reserved stock")
def cancel_reservation(reservation_id: int, db: Session = Depends(get_db)):
    return svc.cancel_reservation(db, reservation_id)


@router.post("/{reservation_id}/fulfill", response_model=ReservationOut,
             summary="Fulfil an order: reserved units leave the warehouse")
def fulfill_reservation(reservation_id: int, db: Session = Depends(get_db)):
    return svc.fulfill_reservation(db, reservation_id)
