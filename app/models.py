"""SQLAlchemy models. See docs/DATABASE.md for the ER diagram."""
import enum
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app import config
from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MovementType(str, enum.Enum):
    IN = "IN"                      # incoming stock (purchase / return)
    OUT = "OUT"                    # outgoing stock (manual, not tied to a reservation)
    ADJUSTMENT = "ADJUSTMENT"      # signed correction (stock-take, damage, ...)
    TRANSFER_OUT = "TRANSFER_OUT"  # leaving source warehouse
    TRANSFER_IN = "TRANSFER_IN"    # arriving at destination warehouse
    RESERVE = "RESERVE"            # order placed  -> reserved +q
    RELEASE = "RELEASE"            # order cancelled -> reserved -q
    SHIPMENT = "SHIPMENT"          # order fulfilled -> on_hand -q AND reserved -q


class ReservationStatus(str, enum.Enum):
    RESERVED = "RESERVED"
    CANCELLED = "CANCELLED"
    FULFILLED = "FULFILLED"


class AlertStatus(str, enum.Enum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    low_stock_threshold: Mapped[int] = mapped_column(
        Integer, default=config.DEFAULT_LOW_STOCK_THRESHOLD
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (CheckConstraint("low_stock_threshold >= 0", name="ck_product_threshold"),)


class Warehouse(Base):
    __tablename__ = "warehouses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(300), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StockLevel(Base):
    """Current quantity of ONE product in ONE warehouse.

    available = on_hand - reserved. The CHECK constraints are the last line of
    defence: even a buggy query can never make stock negative or over-reserved.
    """

    __tablename__ = "stock_levels"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    on_hand: Mapped[int] = mapped_column(Integer, default=0)
    reserved: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    product: Mapped[Product] = relationship(lazy="joined")
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")

    __table_args__ = (
        UniqueConstraint("product_id", "warehouse_id", name="uq_stock_product_warehouse"),
        CheckConstraint("on_hand >= 0", name="ck_stock_on_hand_nonneg"),
        CheckConstraint("reserved >= 0", name="ck_stock_reserved_nonneg"),
        CheckConstraint("reserved <= on_hand", name="ck_stock_reserved_le_on_hand"),
    )

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved


class Transfer(Base):
    __tablename__ = "transfers"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    from_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    to_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_transfer_qty_positive"),
        CheckConstraint("from_warehouse_id <> to_warehouse_id", name="ck_transfer_distinct"),
    )


class Reservation(Base):
    """An order's reservation (header). Lines are in ReservationItem."""

    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_ref: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    status: Mapped[ReservationStatus] = mapped_column(
        Enum(ReservationStatus), default=ReservationStatus.RESERVED, index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, default=None)
    request_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    items: Mapped[list["ReservationItem"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="ReservationItem.id"
    )


class ReservationItem(Base):
    __tablename__ = "reservation_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    quantity: Mapped[int] = mapped_column(Integer)

    __table_args__ = (CheckConstraint("quantity > 0", name="ck_resitem_qty_positive"),)


class StockMovement(Base):
    """Append-only ledger. Every change to a stock level writes exactly one row.

    Invariant (tested): for every stock level,
        on_hand  == SUM(on_hand_delta)   and   reserved == SUM(reserved_delta)
    """

    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    type: Mapped[MovementType] = mapped_column(Enum(MovementType), index=True)
    on_hand_delta: Mapped[int] = mapped_column(Integer, default=0)
    reserved_delta: Mapped[int] = mapped_column(Integer, default=0)
    on_hand_after: Mapped[int] = mapped_column(Integer)
    reserved_after: Mapped[int] = mapped_column(Integer)
    reference: Mapped[str | None] = mapped_column(String(100), default=None)
    reason: Mapped[str | None] = mapped_column(String(500), default=None)
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("transfers.id"), default=None)
    reservation_id: Mapped[int | None] = mapped_column(
        ForeignKey("reservations.id"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    __table_args__ = (Index("ix_movement_product_wh", "product_id", "warehouse_id"),)


class Alert(Base):
    """Low-stock alert. OPEN while available <= product threshold, RESOLVED after restock."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[AlertStatus] = mapped_column(Enum(AlertStatus), default=AlertStatus.OPEN, index=True)
    available: Mapped[int] = mapped_column(Integer)
    threshold: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    product: Mapped[Product] = relationship(lazy="joined")
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
