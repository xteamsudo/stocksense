"""Test setup. By default tests run on a throw-away SQLite file.
To run against PostgreSQL:  TEST_DATABASE_URL=postgresql+psycopg2://user:pw@localhost/db pytest
"""
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app import models  # noqa: E402,F401


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db():
    with SessionLocal() as session:
        yield session


API = "/api/v1"


class Helpers:
    def __init__(self, client):
        self.c = client

    def product(self, sku="P1", threshold=0, **kw):
        r = self.c.post(f"{API}/products", json={"sku": sku, "name": f"Product {sku}",
                                                 "low_stock_threshold": threshold, **kw})
        assert r.status_code == 201, r.text
        return r.json()

    def warehouse(self, code="W1"):
        r = self.c.post(f"{API}/warehouses", json={"code": code, "name": f"Warehouse {code}"})
        assert r.status_code == 201, r.text
        return r.json()

    def move(self, product_id, warehouse_id, type, quantity, **kw):
        return self.c.post(f"{API}/movements", json={"product_id": product_id,
                           "warehouse_id": warehouse_id, "type": type, "quantity": quantity, **kw})

    def stock(self, product_id, warehouse_id):
        r = self.c.get(f"{API}/stock/{product_id}/{warehouse_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def reserve(self, order_ref, items, key=None):
        headers = {"Idempotency-Key": key} if key else {}
        return self.c.post(f"{API}/reservations", json={"order_ref": order_ref, "items": items},
                           headers=headers)


@pytest.fixture()
def h(client):
    return Helpers(client)


@pytest.fixture()
def seeded(h):
    """1 product (threshold 0), 2 warehouses, 100 units in W1."""
    p, w1, w2 = h.product("SKU-1"), h.warehouse("W1"), h.warehouse("W2")
    assert h.move(p["id"], w1["id"], "IN", 100).status_code == 201
    return p, w1, w2
