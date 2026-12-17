"""Proxy script to run order_inventory_worker from workspace root."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db
from app.engines.order_inventory_worker import (
    collect_and_place_orders,
    start_scheduler,
    sync_inventory_and_prices,
    sync_tracking_and_ship,
)

if __name__ == "__main__":
    init_db()
    with SessionLocal() as db:
        print("Running manual sync test...")
        print(sync_inventory_and_prices(db))
        print(collect_and_place_orders(db))
        print(sync_tracking_and_ship(db))
