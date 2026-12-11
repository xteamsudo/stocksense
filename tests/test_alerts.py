from tests.conftest import API


def test_alert_opens_updates_and_resolves(client, h):
    p, w = h.product("LOW", threshold=10), h.warehouse()
    h.move(p["id"], w["id"], "IN", 50)
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}).json()["total"] == 0
    h.move(p["id"], w["id"], "OUT", 45)                       # available 5 <= 10
    open_ = client.get(f"{API}/alerts", params={"status": "OPEN"}).json()
    assert open_["total"] == 1 and open_["items"][0]["available"] == 5
    assert open_["items"][0]["product_sku"] == "LOW"
    h.move(p["id"], w["id"], "OUT", 2)                        # still low -> same alert, no duplicate
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}).json()["total"] == 1
    assert len(client.get(f"{API}/stock/low-stock").json()) == 1
    h.move(p["id"], w["id"], "IN", 100)                       # restocked
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}).json()["total"] == 0
    assert client.get(f"{API}/alerts", params={"status": "RESOLVED"}).json()["total"] == 1
    assert client.get(f"{API}/stock/low-stock").json() == []


def test_reserving_can_trigger_alert(client, h):
    p, w = h.product("RSV", threshold=10), h.warehouse()
    h.move(p["id"], w["id"], "IN", 100)
    h.reserve("O", [{"product_id": p["id"], "warehouse_id": w["id"], "quantity": 95}])
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}).json()["total"] == 1


def test_changing_threshold_reevaluates(client, h):
    p, w = h.product("THR", threshold=0), h.warehouse()
    h.move(p["id"], w["id"], "IN", 20)
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}).json()["total"] == 0
    client.patch(f"{API}/products/{p['id']}", json={"low_stock_threshold": 25})
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}).json()["total"] == 1
