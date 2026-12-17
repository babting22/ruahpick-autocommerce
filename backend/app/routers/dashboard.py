"""[Module 5] Integrated Settlement & Net Profit Dashboard API Router."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AdSpend, AlertLog, CSTicket, Order, Product

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary")
def get_dashboard_summary(
    period: Literal["daily", "weekly", "monthly"] = "monthly",
    db: Session = Depends(get_db),
) -> dict:
    """Return KPIs (revenue, wholesale cost, market fee, ad spend, net profit, margin),
    daily trend series, market breakdown, settlement calendar, and active warnings."""
    now = datetime.now(timezone.utc)
    if period == "daily":
        days = 1
    elif period == "weekly":
        days = 7
    else:
        days = 30

    since_dt = now - timedelta(days=days)
    since_date = since_dt.date()

    orders = db.query(Order).filter(Order.created_at >= since_dt).all()
    ad_spends = db.query(AdSpend).filter(AdSpend.spend_date >= since_date).all()

    total_revenue = sum(o.sale_amount for o in orders)
    total_cost = sum(o.cost_amount for o in orders)
    total_market_fee = sum(o.market_fee for o in orders)
    total_ad_spend = sum(a.amount for a in ad_spends)
    gross_order_profit = sum(o.net_profit for o in orders)
    real_net_profit = gross_order_profit - total_ad_spend
    net_margin_rate = round((real_net_profit / total_revenue) * 100.0, 2) if total_revenue > 0 else 0.0

    # Market comparison (NAVER vs COUPANG)
    market_stats: dict[str, dict] = {
        "NAVER": {"orders": 0, "revenue": 0, "market_fee": 0, "net_profit": 0},
        "COUPANG": {"orders": 0, "revenue": 0, "market_fee": 0, "net_profit": 0},
    }
    daily_map: dict[str, dict] = defaultdict(
        lambda: {"date": "", "revenue": 0, "net_profit": 0, "orders": 0}
    )
    settlement_map: dict[str, dict] = defaultdict(
        lambda: {"date": "", "naver_amount": 0, "coupang_amount": 0, "total_amount": 0}
    )

    for o in orders:
        m = o.market_name if o.market_name in market_stats else "NAVER"
        market_stats[m]["orders"] += 1
        market_stats[m]["revenue"] += o.sale_amount
        market_stats[m]["market_fee"] += o.market_fee
        market_stats[m]["net_profit"] += o.net_profit

        day_str = o.created_at.strftime("%Y-%m-%d") if o.created_at else date.today().isoformat()
        daily_map[day_str]["date"] = day_str
        daily_map[day_str]["revenue"] += o.sale_amount
        daily_map[day_str]["net_profit"] += o.net_profit
        daily_map[day_str]["orders"] += 1

        settle_date = o.settlement_expected_date or (
            date.today() + timedelta(days=3 if m == "NAVER" else 14)
        )
        s_key = settle_date.isoformat()
        payout = max(0, o.sale_amount - o.market_fee)
        settlement_map[s_key]["date"] = s_key
        if m == "NAVER":
            settlement_map[s_key]["naver_amount"] += payout
        else:
            settlement_map[s_key]["coupang_amount"] += payout
        settlement_map[s_key]["total_amount"] += payout

    daily_trend = sorted(daily_map.values(), key=lambda x: x["date"])
    settlement_calendar = sorted(settlement_map.values(), key=lambda x: x["date"])

    # Active alerts + low stock / reverse margin watchlist
    alerts = (
        db.query(AlertLog)
        .filter(AlertLog.resolved.is_(False))
        .order_by(AlertLog.created_at.desc())
        .limit(15)
        .all()
    )
    risk_products = (
        db.query(Product)
        .filter((Product.stock_qty < 5) | (Product.expected_margin_rate < 18.0))
        .all()
    )

    product_counts = {
        "total": db.query(Product).count(),
        "active": db.query(Product).filter(Product.status == "ACTIVE").count(),
        "pending": db.query(Product).filter(Product.status == "PENDING").count(),
        "out_of_stock": db.query(Product).filter(Product.status == "OUT_OF_STOCK").count(),
        "halted": db.query(Product).filter(Product.status == "HALTED").count(),
    }
    urgent_cs_count = (
        db.query(CSTicket)
        .filter(CSTicket.handling_mode == "ESCALATED", CSTicket.status != "RESOLVED")
        .count()
    )

    return {
        "period": period,
        "kpi": {
            "total_revenue": total_revenue,
            "total_cost": total_cost,
            "total_market_fee": total_market_fee,
            "total_ad_spend": total_ad_spend,
            "real_net_profit": real_net_profit,
            "net_margin_rate": net_margin_rate,
            "order_count": len(orders),
        },
        "product_counts": product_counts,
        "urgent_cs_count": urgent_cs_count,
        "market_comparison": market_stats,
        "daily_trend": daily_trend,
        "settlement_calendar": settlement_calendar,
        "alerts": [
            {
                "id": a.id,
                "alert_type": a.alert_type,
                "severity": a.severity,
                "product_id": a.product_id,
                "title": a.title,
                "message": a.message,
                "telegram_sent": a.telegram_sent,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in alerts
        ],
        "risk_products": [
            {
                "id": p.id,
                "product_name": p.product_name,
                "supplier_name": p.supplier_name,
                "stock_qty": p.stock_qty,
                "expected_margin_rate": p.expected_margin_rate,
                "status": p.status,
            }
            for p in risk_products
        ],
    }


@router.patch("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: str, db: Session = Depends(get_db)) -> dict:
    alert = db.query(AlertLog).filter(AlertLog.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    alert.resolved = True
    db.commit()
    return {"id": alert.id, "resolved": True}
