from tests.conftest import API


def test_in_out_adjustment_and_history(client, h):
    p, w = h.product(), h.warehouse()
    assert h.move(p["id"], w["id"], "IN", 50, reference="PO-1").status_code == 201
    assert h.move(p["id"], w["id"], "OUT", 20).status_code == 201
    assert h.move(p["id"], w["id"], "ADJUSTMENT", -5, reason="damaged").status_code == 201
    assert h.move(p["id"], w["id"], "ADJUSTMENT", 2, reason="found").status_code == 201
    s = h.stock(p["id"], w["id"])
    assert (s["on_hand"], s["reserved"], s["available"]) == (27, 0, 27)
    hist = client.get(f"{API}/movements", params={"product_id": p["id"]}).json()
    assert hist["total"] == 4
    assert [m["type"] for m in hist["items"]] == ["ADJUSTMENT", "ADJUSTMENT", "OUT", "IN"]  # newest first
    assert hist["items"][-1]["on_hand_after"] == 50


def test_cannot_remove_more_than_available(client, h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 10)
    r = h.move(p["id"], w["id"], "OUT", 11)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_STOCK"
    assert h.stock(p["id"], w["id"])["on_hand"] == 10  # unchanged


def test_out_on_never_stocked_location_is_409_not_500(client, h):
    p, w = h.product(), h.warehouse()
    r = h.move(p["id"], w["id"], "OUT", 1)
    assert r.status_code == 409


def test_cannot_remove_reserved_units(client, h, seeded):
    p, w1, _ = seeded
    assert h.reserve("O1", [{"product_id": p["id"], "warehouse_id": w1["id"], "quantity": 90}]).status_code == 201
    assert h.move(p["id"], w1["id"], "OUT", 11).status_code == 409   # only 10 available
    assert h.move(p["id"], w1["id"], "OUT", 10).status_code == 201


def test_validation(client, h):
    p, w = h.product(), h.warehouse()
    assert h.move(p["id"], w["id"], "IN", -1).status_code == 422
    assert h.move(p["id"], w["id"], "IN", 0).status_code == 422
    assert h.move(p["id"], w["id"], "ADJUSTMENT", 5).status_code == 422  # reason required
    assert h.move(999, w["id"], "IN", 1).status_code == 404
    assert h.move(p["id"], 999, "IN", 1).status_code == 404
