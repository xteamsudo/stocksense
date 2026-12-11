"""The most important tests: prove there is NO overselling under simultaneous requests.

Each worker thread uses its own DB session/connection, exactly like separate API requests.
A Barrier makes all threads fire at the same moment to maximise contention.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app.database import SessionLocal
from app.errors import ConflictError, InsufficientStockError
from app.models import MovementType, Reservation, StockLevel, StockMovement
from app.schemas import ReservationCreate, ReservationItemIn, TransferCreate
from app.services import reservations as res_svc
from app.services import stock as stock_svc
from app.services import transfers as tr_svc
from tests.conftest import API


def run_parallel(fn, n):
    barrier = threading.Barrier(n)

    def wrapped(i):
        barrier.wait()
        try:
            return ("ok", fn(i))
        except (InsufficientStockError, ConflictError) as e:
            return ("rejected", e)

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(wrapped, range(n)))


def _reserve(product_id, warehouse_id, qty, ref, key=None):
    with SessionLocal() as s:
        return res_svc.create_reservation(
            s,
            ReservationCreate(order_ref=ref, items=[ReservationItemIn(
                product_id=product_id, warehouse_id=warehouse_id, quantity=qty)]),
            key,
        )


def _level(product_id, warehouse_id):
    with SessionLocal() as s:
        return s.scalar(select(StockLevel).where(StockLevel.product_id == product_id,
                                                 StockLevel.warehouse_id == warehouse_id))


def test_50_buyers_for_10_units_only_10_succeed(h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 10)
    results = run_parallel(lambda i: _reserve(p["id"], w["id"], 1, f"ORD-{i}"), 50)
    ok = [r for r in results if r[0] == "ok"]
    rejected = [r for r in results if r[0] == "rejected"]
    assert len(ok) == 10 and len(rejected) == 40
    lv = _level(p["id"], w["id"])
    assert (lv.on_hand, lv.reserved, lv.available) == (10, 10, 0)
    with SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(Reservation)) == 10


def test_mixed_quantities_never_exceed_stock(h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 100)
    results = run_parallel(lambda i: _reserve(p["id"], w["id"], 3, f"M-{i}"), 40)  # wants 120
    assert sum(1 for r in results if r[0] == "ok") == 33
    lv = _level(p["id"], w["id"])
    assert lv.reserved == 99 and lv.available == 1


def test_reservation_vs_manual_out_race(h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 5)

    def worker(i):
        if i % 2 == 0:
            return _reserve(p["id"], w["id"], 1, f"RACE-{i}")
        with SessionLocal() as s:
            try:
                stock_svc.remove(s, p["id"], w["id"], 1, MovementType.OUT)
                s.commit()
            except Exception:
                s.rollback()
                raise

    run_parallel(worker, 20)
    lv = _level(p["id"], w["id"])
    assert lv.on_hand >= 0 and lv.reserved >= 0 and lv.reserved <= lv.on_hand
    assert lv.on_hand - lv.reserved >= 0


def test_concurrent_cancel_releases_only_once(h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 20)
    rid = _reserve(p["id"], w["id"], 5, "CANCEL-ME")[0].id

    def cancel(_):
        with SessionLocal() as s:
            return res_svc.cancel_reservation(s, rid)

    results = run_parallel(cancel, 10)
    assert sum(1 for r in results if r[0] == "ok") == 1
    lv = _level(p["id"], w["id"])
    assert lv.reserved == 0 and lv.on_hand == 20


def test_concurrent_cancel_and_fulfil_only_one_wins(h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 20)
    rid = _reserve(p["id"], w["id"], 5, "CF")[0].id

    def act(i):
        with SessionLocal() as s:
            return (res_svc.cancel_reservation if i % 2 else res_svc.fulfill_reservation)(s, rid)

    results = run_parallel(act, 8)
    assert sum(1 for r in results if r[0] == "ok") == 1
    lv = _level(p["id"], w["id"])
    assert lv.reserved == 0 and lv.on_hand in (20, 15)


def test_same_idempotency_key_in_parallel_creates_one_order(h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 50)
    results = run_parallel(lambda i: _reserve(p["id"], w["id"], 10, "IDEM-PAR", "same-key"), 15)
    assert all(r[0] == "ok" for r in results)
    assert len({r[1][0].id for r in results}) == 1
    assert sum(1 for r in results if r[1][1] is False) == 1     # exactly one real creation
    assert _level(p["id"], w["id"]).reserved == 10


def test_opposite_transfers_do_not_deadlock_and_conserve_stock(h):
    p, w1, w2 = h.product(), h.warehouse("A"), h.warehouse("B")
    h.move(p["id"], w1["id"], "IN", 100)
    h.move(p["id"], w2["id"], "IN", 100)

    def transfer(i):
        a, b = (w1["id"], w2["id"]) if i % 2 == 0 else (w2["id"], w1["id"])
        with SessionLocal() as s:
            return tr_svc.create_transfer(s, TransferCreate(
                product_id=p["id"], from_warehouse_id=a, to_warehouse_id=b, quantity=3))

    results = run_parallel(transfer, 30)
    assert all(r[0] == "ok" for r in results)
    total = _level(p["id"], w1["id"]).on_hand + _level(p["id"], w2["id"]).on_hand
    assert total == 200


def test_concurrent_transfers_cannot_overdraw_source(h):
    p, w1, w2 = h.product(), h.warehouse("A"), h.warehouse("B")
    h.move(p["id"], w1["id"], "IN", 10)

    def transfer(_):
        with SessionLocal() as s:
            return tr_svc.create_transfer(s, TransferCreate(
                product_id=p["id"], from_warehouse_id=w1["id"], to_warehouse_id=w2["id"], quantity=4))

    results = run_parallel(transfer, 10)
    assert sum(1 for r in results if r[0] == "ok") == 2           # 10 // 4
    assert _level(p["id"], w1["id"]).on_hand == 2
    assert _level(p["id"], w2["id"]).on_hand == 8


def test_http_level_overselling_prevention(client, h):
    """Same scenario through the real HTTP layer."""
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 5)

    def call(i):
        r = client.post(f"{API}/reservations", json={"order_ref": f"HTTP-{i}", "items": [
            {"product_id": p["id"], "warehouse_id": w["id"], "quantity": 1}]})
        return r.status_code

    barrier = threading.Barrier(20)

    def go(i):
        barrier.wait()
        return call(i)

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(go, range(20)))
    assert codes.count(201) == 5 and codes.count(409) == 15
    s = h.stock(p["id"], w["id"])
    assert (s["on_hand"], s["reserved"], s["available"]) == (5, 5, 0)


def test_ledger_always_matches_stock_levels(h):
    """Invariant: on_hand == SUM(on_hand_delta) and reserved == SUM(reserved_delta)."""
    p, w1, w2 = h.product(), h.warehouse("A"), h.warehouse("B")
    h.move(p["id"], w1["id"], "IN", 200)
    run_parallel(lambda i: _reserve(p["id"], w1["id"], 2, f"L-{i}"), 30)
    for rid in range(1, 11):
        with SessionLocal() as s:
            res_svc.cancel_reservation(s, rid)
    for rid in range(11, 16):
        with SessionLocal() as s:
            res_svc.fulfill_reservation(s, rid)
    with SessionLocal() as s:
        tr_svc.create_transfer(s, TransferCreate(product_id=p["id"], from_warehouse_id=w1["id"],
                                                 to_warehouse_id=w2["id"], quantity=50))
    h.move(p["id"], w2["id"], "ADJUSTMENT", -7, reason="damage")

    with SessionLocal() as s:
        for lv in s.scalars(select(StockLevel)).all():
            oh, rs = s.execute(
                select(func.sum(StockMovement.on_hand_delta), func.sum(StockMovement.reserved_delta))
                .where(StockMovement.product_id == lv.product_id,
                       StockMovement.warehouse_id == lv.warehouse_id)
            ).one()
            assert lv.on_hand == oh and lv.reserved == rs
