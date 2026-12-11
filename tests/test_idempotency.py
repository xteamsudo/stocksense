def item(p, w, q):
    return {"product_id": p["id"], "warehouse_id": w["id"], "quantity": q}


def test_same_key_same_body_reserves_once(client, h, seeded):
    p, w1, _ = seeded
    r1 = h.reserve("IDEM-1", [item(p, w1, 10)], key="key-1")
    r2 = h.reserve("IDEM-1", [item(p, w1, 10)], key="key-1")
    r3 = h.reserve("IDEM-1", [item(p, w1, 10)], key="key-1")
    assert r1.status_code == 201
    assert r2.status_code == 200 and r2.headers["Idempotent-Replayed"] == "true"
    assert r1.json()["id"] == r2.json()["id"] == r3.json()["id"]
    assert h.stock(p["id"], w1["id"])["reserved"] == 10   # NOT 30


def test_same_key_different_body_rejected(client, h, seeded):
    p, w1, _ = seeded
    h.reserve("IDEM-2", [item(p, w1, 10)], key="key-2")
    r = h.reserve("IDEM-2", [item(p, w1, 99)], key="key-2")
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert h.stock(p["id"], w1["id"])["reserved"] == 10


def test_failed_request_does_not_burn_the_key(client, h, seeded):
    p, w1, _ = seeded
    assert h.reserve("IDEM-3", [item(p, w1, 1000)], key="key-3").status_code == 409
    h.move(p["id"], w1["id"], "IN", 1000)                     # restock, client retries same key
    assert h.reserve("IDEM-3", [item(p, w1, 1000)], key="key-3").status_code == 201
