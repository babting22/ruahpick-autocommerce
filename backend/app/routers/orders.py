"""Orders & Worker Control API Router."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Order, Product
from app.engines.order_inventory_worker import (
    collect_and_place_orders,
    sync_inventory_and_prices,
    sync_tracking_and_ship,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.get("")
def list_orders(status: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    q = db.query(Order)
    if status:
        q = q.filter(Order.order_status == status)
    orders = q.order_by(Order.created_at.desc()).all()

    results = []
    for o in orders:
        results.append({
            "id": o.id,
            "market_name": o.market_name,
            "market_order_id": o.market_order_id,
            "product_id": o.product_id,
            "product_name": o.product.product_name if o.product else "상품 정보 없음",
            "option_type": o.option_type,
            "qty": o.qty,
            "sale_amount": o.sale_amount,
            "cost_amount": o.cost_amount,
            "market_fee": o.market_fee,
            "net_profit": o.net_profit,
            "tracking_number": o.tracking_number,
            "order_status": o.order_status,
            "created_at": o.created_at.isoformat() if o.created_at else None,
        })
    return results


@router.post("/worker/inventory-sync")
def trigger_inventory_sync(db: Session = Depends(get_db)) -> dict:
    return sync_inventory_and_prices(db)


@router.post("/worker/auto-order")
def trigger_auto_order(db: Session = Depends(get_db)) -> dict:
    return collect_and_place_orders(db)


@router.post("/worker/tracking-sync")
def trigger_tracking_sync(db: Session = Depends(get_db)) -> dict:
    return sync_tracking_and_ship(db)
