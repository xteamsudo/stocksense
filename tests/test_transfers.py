from tests.conftest import API


def test_transfer_moves_stock_and_writes_two_movements(client, h, seeded):
    p, w1, w2 = seeded
    r = client.post(f"{API}/transfers", json={"product_id": p["id"], "from_warehouse_id": w1["id"],
                                              "to_warehouse_id": w2["id"], "quantity": 40, "note": "rebalance"})
    assert r.status_code == 201
    tid = r.json()["id"]
    assert h.stock(p["id"], w1["id"])["on_hand"] == 60
    assert h.stock(p["id"], w2["id"])["on_hand"] == 40
    moves = client.get(f"{API}/movements", params={"reference": f"TRANSFER-{tid}"}).json()["items"]
    assert sorted(m["type"] for m in moves) == ["TRANSFER_IN", "TRANSFER_OUT"]
    assert all(m["transfer_id"] == tid for m in moves)
    total = client.get(f"{API}/stock/{p['id']}").json()
    assert total["total_on_hand"] == 100                    # transfer never creates/destroys stock


def test_transfer_insufficient_changes_nothing(client, h, seeded):
    p, w1, w2 = seeded
    r = client.post(f"{API}/transfers", json={"product_id": p["id"], "from_warehouse_id": w1["id"],
                                              "to_warehouse_id": w2["id"], "quantity": 101})
    assert r.status_code == 409
    assert h.stock(p["id"], w1["id"])["on_hand"] == 100
    assert client.get(f"{API}/stock", params={"warehouse_id": w2["id"]}).json()["total"] == 0
    assert client.get(f"{API}/transfers").json()["total"] == 0


def test_transfer_cannot_take_reserved_units(client, h, seeded):
    p, w1, w2 = seeded
    h.reserve("R", [{"product_id": p["id"], "warehouse_id": w1["id"], "quantity": 80}])
    body = {"product_id": p["id"], "from_warehouse_id": w1["id"], "to_warehouse_id": w2["id"]}
    assert client.post(f"{API}/transfers", json={**body, "quantity": 21}).status_code == 409
    assert client.post(f"{API}/transfers", json={**body, "quantity": 20}).status_code == 201


def test_transfer_validation(client, h, seeded):
    p, w1, w2 = seeded
    same = {"product_id": p["id"], "from_warehouse_id": w1["id"], "to_warehouse_id": w1["id"], "quantity": 1}
    assert client.post(f"{API}/transfers", json=same).status_code == 422
    bad = {"product_id": p["id"], "from_warehouse_id": w1["id"], "to_warehouse_id": 999, "quantity": 1}
    assert client.post(f"{API}/transfers", json=bad).status_code == 404
    assert client.post(f"{API}/transfers", json={**bad, "to_warehouse_id": w2["id"], "quantity": 0}).status_code == 422
    assert client.get(f"{API}/transfers/999").status_code == 404
