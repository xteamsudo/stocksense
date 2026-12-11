from tests.conftest import API


def item(p, w, q):
    return {"product_id": p["id"], "warehouse_id": w["id"], "quantity": q}


def test_reserve_cancel_fulfil_cycle(client, h, seeded):
    p, w1, _ = seeded
    r = h.reserve("ORD-1", [item(p, w1, 30)])
    assert r.status_code == 201 and r.json()["status"] == "RESERVED"
    s = h.stock(p["id"], w1["id"])
    assert (s["on_hand"], s["reserved"], s["available"]) == (100, 30, 70)

    rid = r.json()["id"]
    c = client.post(f"{API}/reservations/{rid}/cancel")
    assert c.status_code == 200 and c.json()["status"] == "CANCELLED"
    s = h.stock(p["id"], w1["id"])
    assert (s["on_hand"], s["reserved"], s["available"]) == (100, 0, 100)

    r2 = h.reserve("ORD-2", [item(p, w1, 40)]).json()
    f = client.post(f"{API}/reservations/{r2['id']}/fulfill")
    assert f.status_code == 200 and f.json()["status"] == "FULFILLED"
    s = h.stock(p["id"], w1["id"])
    assert (s["on_hand"], s["reserved"], s["available"]) == (60, 0, 60)


def test_cannot_reserve_more_than_available(client, h, seeded):
    p, w1, _ = seeded
    assert h.reserve("A", [item(p, w1, 100)]).status_code == 201
    r = h.reserve("B", [item(p, w1, 1)])
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_STOCK"
    assert r.json()["error"]["available"] == 0


def test_multi_item_order_is_all_or_nothing(client, h, seeded):
    p, w1, _ = seeded
    p2 = h.product("SKU-2")
    h.move(p2["id"], w1["id"], "IN", 5)
    r = h.reserve("BIG", [item(p, w1, 10), item(p2, w1, 6)])  # 2nd line impossible
    assert r.status_code == 409
    assert h.stock(p["id"], w1["id"])["reserved"] == 0          # first line was rolled back
    assert client.get(f"{API}/reservations").json()["total"] == 0
    assert client.get(f"{API}/movements", params={"type": "RESERVE"}).json()["total"] == 0


def test_double_cancel_and_cancel_after_fulfil_rejected(client, h, seeded):
    p, w1, _ = seeded
    rid = h.reserve("X", [item(p, w1, 5)]).json()["id"]
    assert client.post(f"{API}/reservations/{rid}/cancel").status_code == 200
    r = client.post(f"{API}/reservations/{rid}/cancel")
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert h.stock(p["id"], w1["id"])["reserved"] == 0  # not released twice (would be negative/corrupt)

    rid2 = h.reserve("Y", [item(p, w1, 5)]).json()["id"]
    assert client.post(f"{API}/reservations/{rid2}/fulfill").status_code == 200
    assert client.post(f"{API}/reservations/{rid2}/cancel").status_code == 409
    assert client.post(f"{API}/reservations/{rid2}/fulfill").status_code == 409
    assert h.stock(p["id"], w1["id"])["on_hand"] == 95


def test_auto_warehouse_picks_one_with_most_stock(client, h, seeded):
    p, w1, w2 = seeded
    h.move(p["id"], w2["id"], "IN", 300)
    r = h.reserve("AUTO", [{"product_id": p["id"], "quantity": 10}]).json()
    assert r["items"][0]["warehouse_id"] == w2["id"]
    # quantity no single warehouse can cover -> clear error mentioning total
    r = h.reserve("TOOBIG", [{"product_id": p["id"], "quantity": 350}])
    assert r.status_code == 409 and r.json()["error"]["available"] == 390


def test_duplicate_order_ref_and_unknown_refs(client, h, seeded):
    p, w1, _ = seeded
    assert h.reserve("DUP", [item(p, w1, 1)]).status_code == 201
    r = h.reserve("DUP", [item(p, w1, 1)])
    assert r.status_code == 409 and r.json()["error"]["code"] == "ORDER_ALREADY_EXISTS"
    assert h.reserve("N", [{"product_id": 999, "warehouse_id": w1["id"], "quantity": 1}]).status_code == 404
    assert h.reserve("E", []).status_code == 422


def test_same_product_lines_are_merged(client, h, seeded):
    p, w1, _ = seeded
    r = h.reserve("M", [item(p, w1, 3), item(p, w1, 4)]).json()
    assert len(r["items"]) == 1 and r["items"][0]["quantity"] == 7


def test_list_filters(client, h, seeded):
    p, w1, _ = seeded
    rid = h.reserve("L1", [item(p, w1, 1)]).json()["id"]
    h.reserve("L2", [item(p, w1, 1)])
    client.post(f"{API}/reservations/{rid}/cancel")
    assert client.get(f"{API}/reservations", params={"status": "CANCELLED"}).json()["total"] == 1
    assert client.get(f"{API}/reservations", params={"order_ref": "L2"}).json()["total"] == 1
