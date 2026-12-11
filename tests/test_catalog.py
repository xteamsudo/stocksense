from tests.conftest import API


def test_product_crud_and_search(client, h):
    p = h.product("ABC-1", description="x")
    assert client.get(f"{API}/products/{p['id']}").json()["sku"] == "ABC-1"
    assert client.patch(f"{API}/products/{p['id']}", json={"name": "New"}).json()["name"] == "New"
    h.product("XYZ-9")
    r = client.get(f"{API}/products", params={"q": "abc"}).json()
    assert r["total"] == 1 and r["items"][0]["sku"] == "ABC-1"
    assert client.get(f"{API}/products", params={"limit": 1}).json()["total"] == 2


def test_duplicate_sku_rejected(client, h):
    h.product("DUP")
    r = client.post(f"{API}/products", json={"sku": "dup", "name": "again"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_SKU"


def test_validation_errors_are_clean(client):
    r = client.post(f"{API}/products", json={"sku": "", "name": "x"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_warehouse_crud_and_duplicates(client, h):
    w = h.warehouse("LHR")
    assert client.get(f"{API}/warehouses/{w['id']}").json()["code"] == "LHR"
    assert client.post(f"{API}/warehouses", json={"code": "lhr", "name": "x"}).status_code == 409
    assert client.get(f"{API}/warehouses/999").status_code == 404


def test_delete_blocked_when_history_exists(client, h):
    p, w = h.product(), h.warehouse()
    h.move(p["id"], w["id"], "IN", 5)
    assert client.delete(f"{API}/products/{p['id']}").status_code == 409
    assert client.delete(f"{API}/warehouses/{w['id']}").status_code == 409
    p2 = h.product("EMPTY")
    assert client.delete(f"{API}/products/{p2['id']}").status_code == 204
