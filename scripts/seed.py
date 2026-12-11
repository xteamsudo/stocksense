"""Load sample products, warehouses and opening stock through the public API.

    python scripts/seed.py                       # uses http://localhost:8000
    BASE_URL=http://host:8000 python scripts/seed.py

Safe to run twice: existing SKUs / warehouse codes are skipped (opening stock is only
added the first time).
"""
import json
import os
import pathlib
import sys

import requests

BASE = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/") + "/api/v1"
DATA = json.loads((pathlib.Path(__file__).parent.parent / "data" / "sample_data.json").read_text())


def main() -> int:
    try:
        requests.get(BASE.replace("/api/v1", "/health"), timeout=5).raise_for_status()
    except requests.RequestException as e:
        print(f"Cannot reach the API at {BASE}: {e}\nStart it first:  uvicorn app.main:app")
        return 1

    wh_ids, pr_ids, fresh = {}, {}, False
    for w in DATA["warehouses"]:
        r = requests.post(f"{BASE}/warehouses", json=w)
        if r.status_code == 201:
            wh_ids[w["code"]] = r.json()["id"]
            fresh = True
        else:
            found = requests.get(f"{BASE}/warehouses", params={"q": w["code"]}).json()["items"]
            wh_ids[w["code"]] = next(x["id"] for x in found if x["code"] == w["code"])
    for p in DATA["products"]:
        r = requests.post(f"{BASE}/products", json=p)
        if r.status_code == 201:
            pr_ids[p["sku"]] = r.json()["id"]
        else:
            found = requests.get(f"{BASE}/products", params={"q": p["sku"]}).json()["items"]
            pr_ids[p["sku"]] = next(x["id"] for x in found if x["sku"] == p["sku"])

    if fresh:
        for s in DATA["stock"]:
            r = requests.post(f"{BASE}/movements", json={
                "product_id": pr_ids[s["sku"]], "warehouse_id": wh_ids[s["warehouse"]],
                "type": "IN", "quantity": s["quantity"], "reference": "OPENING-STOCK",
                "reason": "Seed data"})
            r.raise_for_status()
    print(f"Seeded {len(wh_ids)} warehouses, {len(pr_ids)} products"
          f"{', opening stock added' if fresh else ' (already existed, stock untouched)'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
