"""LIVE OVERSELLING DEMO - run this in front of the judges.

Creates a brand-new product with only N units of stock, then fires M simultaneous
order requests (default: 10 units, 50 buyers). A correct system accepts exactly N
orders and rejects the rest; stock never goes negative.

    python scripts/concurrency_demo.py
    BASE_URL=http://localhost:8000 python scripts/concurrency_demo.py --stock 10 --buyers 50
"""
import argparse
import os
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import requests

BASE = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/") + "/api/v1"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock", type=int, default=10)
    ap.add_argument("--buyers", type=int, default=50)
    args = ap.parse_args()

    tag = str(int(time.time()))
    p = requests.post(f"{BASE}/products", json={"sku": f"DEMO-{tag}", "name": "Concurrency demo item",
                                                "low_stock_threshold": 0}).json()
    w = requests.post(f"{BASE}/warehouses", json={"code": f"DEMO-{tag}", "name": "Demo warehouse"}).json()
    requests.post(f"{BASE}/movements", json={"product_id": p["id"], "warehouse_id": w["id"],
                                             "type": "IN", "quantity": args.stock}).raise_for_status()
    print(f"Product {p['sku']} has {args.stock} units. {args.buyers} buyers each try to buy 1, "
          f"all at the same instant...\n")

    barrier = threading.Barrier(args.buyers)

    def buy(i):
        barrier.wait()
        r = requests.post(f"{BASE}/reservations", json={"order_ref": f"DEMO-{tag}-{i}", "items": [
            {"product_id": p["id"], "warehouse_id": w["id"], "quantity": 1}]})
        return r.status_code

    started = time.time()
    with ThreadPoolExecutor(max_workers=args.buyers) as pool:
        codes = Counter(pool.map(buy, range(args.buyers)))
    elapsed = time.time() - started

    level = requests.get(f"{BASE}/stock/{p['id']}/{w['id']}").json()
    print(f"  201 Created (order accepted) : {codes.get(201, 0)}")
    print(f"  409 Conflict (out of stock)  : {codes.get(409, 0)}")
    print(f"  other                        : {sum(v for k, v in codes.items() if k not in (201, 409))}")
    print(f"  finished in {elapsed:.2f}s")
    print(f"\n  Final stock -> on_hand={level['on_hand']} reserved={level['reserved']} "
          f"available={level['available']}")

    ok = (codes.get(201, 0) == min(args.stock, args.buyers)
          and level["available"] == max(args.stock - args.buyers, 0)
          and level["available"] >= 0)
    print("\n  RESULT:", "PASS - zero overselling" if ok else "FAIL - overselling detected!")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
