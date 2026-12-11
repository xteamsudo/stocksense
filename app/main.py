"""StockSense API entrypoint.  Run:  uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from sqlalchemy import text

from app import __version__
from app.database import SessionLocal, init_db
from app.errors import register_error_handlers
from app.routers import alerts, movements, products, reservations, stock, transfers, warehouses

DESCRIPTION = """
**StockSense** tracks inventory across multiple warehouses, reserves stock for orders,
and moves stock between warehouses - without ever overselling.

* **Stock** = `on_hand` (physical) - `reserved` (promised) = `available` (sellable)
* Every change is recorded in an append-only **movement ledger**
* Reservations are **all-or-nothing** and support **`Idempotency-Key`** for safe retries
* Overselling is prevented with atomic conditional SQL updates (see docs/ARCHITECTURE.md)
"""


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="StockSense - Multi-Warehouse Inventory Engine",
    version=__version__,
    description=DESCRIPTION,
    lifespan=lifespan,
)
register_error_handlers(app)

API_PREFIX = "/api/v1"
for r in (products, warehouses, stock, movements, reservations, transfers, alerts):
    app.include_router(r.router, prefix=API_PREFIX)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["Health"], summary="Liveness + database check")
def health():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__}
