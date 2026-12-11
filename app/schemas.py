"""Pydantic request/response models (these also drive the Swagger docs)."""
from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app import config
from app.models import AlertStatus, MovementType, ReservationStatus

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ products
class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=64, examples=["SKU-1001"])
    name: str = Field(min_length=1, max_length=200, examples=["Wireless Mouse"])
    description: str | None = Field(default=None, max_length=2000)
    low_stock_threshold: int = Field(default=config.DEFAULT_LOW_STOCK_THRESHOLD, ge=0)

    @field_validator("sku", "name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    low_stock_threshold: int | None = Field(default=None, ge=0)


class ProductOut(ORM):
    id: int
    sku: str
    name: str
    description: str | None
    low_stock_threshold: int
    created_at: datetime


# ---------------------------------------------------------------- warehouses
class WarehouseCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32, examples=["LHR-01"])
    name: str = Field(min_length=1, max_length=200, examples=["Lahore Central"])
    location: str | None = Field(default=None, max_length=300, examples=["Lahore, Pakistan"])

    @field_validator("code", "name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class WarehouseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=300)


class WarehouseOut(ORM):
    id: int
    code: str
    name: str
    location: str | None
    created_at: datetime


# --------------------------------------------------------------------- stock
class StockLevelOut(BaseModel):
    product_id: int
    product_sku: str
    product_name: str
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    on_hand: int = Field(description="Physical units in the warehouse")
    reserved: int = Field(description="Units promised to open orders")
    available: int = Field(description="on_hand - reserved: what can still be sold")
    low_stock_threshold: int
    updated_at: datetime

    @classmethod
    def from_level(cls, lv) -> "StockLevelOut":
        return cls(
            product_id=lv.product_id, product_sku=lv.product.sku, product_name=lv.product.name,
            warehouse_id=lv.warehouse_id, warehouse_code=lv.warehouse.code,
            warehouse_name=lv.warehouse.name, on_hand=lv.on_hand, reserved=lv.reserved,
            available=lv.available, low_stock_threshold=lv.product.low_stock_threshold,
            updated_at=lv.updated_at,
        )


class StockSummaryOut(BaseModel):
    product_id: int
    sku: str
    name: str
    total_on_hand: int
    total_reserved: int
    total_available: int
    locations: list[StockLevelOut]


# ----------------------------------------------------------------- movements
class MovementCreate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"product_id": 1, "warehouse_id": 1, "type": "IN", "quantity": 100,
         "reference": "PO-5001", "reason": "Supplier delivery"},
        {"product_id": 1, "warehouse_id": 1, "type": "ADJUSTMENT", "quantity": -3,
         "reason": "3 units damaged during stock-take"},
    ]})

    product_id: int
    warehouse_id: int
    type: Literal["IN", "OUT", "ADJUSTMENT"]
    quantity: int = Field(description="IN/OUT: positive. ADJUSTMENT: signed (+ adds, - removes), non-zero")
    reference: str | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _check(self):
        if self.quantity == 0:
            raise ValueError("quantity must not be 0")
        if self.type in ("IN", "OUT") and self.quantity < 0:
            raise ValueError("quantity must be positive for IN/OUT (use ADJUSTMENT for negative changes)")
        if self.type == "ADJUSTMENT" and not (self.reason and self.reason.strip()):
            raise ValueError("reason is required for ADJUSTMENT")
        return self


class MovementOut(ORM):
    id: int
    product_id: int
    warehouse_id: int
    type: MovementType
    on_hand_delta: int
    reserved_delta: int
    on_hand_after: int
    reserved_after: int
    reference: str | None
    reason: str | None
    transfer_id: int | None
    reservation_id: int | None
    created_at: datetime


# -------------------------------------------------------------- reservations
class ReservationItemIn(BaseModel):
    product_id: int
    warehouse_id: int | None = Field(
        default=None,
        description="Optional. If omitted, the warehouse with the most available stock that can "
                    "cover the whole quantity is chosen automatically.",
    )
    quantity: int = Field(gt=0)


class ReservationCreate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"order_ref": "ORD-2026-0001",
         "items": [{"product_id": 1, "warehouse_id": 1, "quantity": 2},
                   {"product_id": 2, "quantity": 1}]}
    ]})

    order_ref: str = Field(min_length=1, max_length=100)
    items: list[ReservationItemIn] = Field(min_length=1, max_length=100)

    @field_validator("order_ref")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class ReservationItemOut(ORM):
    id: int
    product_id: int
    warehouse_id: int
    quantity: int


class ReservationOut(ORM):
    id: int
    order_ref: str
    status: ReservationStatus
    idempotency_key: str | None
    items: list[ReservationItemOut]
    created_at: datetime
    updated_at: datetime


# ----------------------------------------------------------------- transfers
class TransferCreate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"product_id": 1, "from_warehouse_id": 1, "to_warehouse_id": 2, "quantity": 25,
         "note": "Rebalance stock for Karachi demand"}
    ]})

    product_id: int
    from_warehouse_id: int
    to_warehouse_id: int
    quantity: int = Field(gt=0)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _distinct(self):
        if self.from_warehouse_id == self.to_warehouse_id:
            raise ValueError("from_warehouse_id and to_warehouse_id must be different")
        return self


class TransferOut(ORM):
    id: int
    product_id: int
    from_warehouse_id: int
    to_warehouse_id: int
    quantity: int
    note: str | None
    created_at: datetime


# -------------------------------------------------------------------- alerts
class AlertOut(ORM):
    id: int
    product_id: int
    warehouse_id: int
    status: AlertStatus
    available: int
    threshold: int
    created_at: datetime
    resolved_at: datetime | None
    product_sku: str | None = None
    warehouse_code: str | None = None

    @classmethod
    def from_alert(cls, a) -> "AlertOut":
        out = cls.model_validate(a)
        out.product_sku = a.product.sku
        out.warehouse_code = a.warehouse.code
        return out
