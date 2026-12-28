"""[Module 4] 24-Hour Inventory Sync, Auto-Ordering & Tracking Update Pipeline."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from app.adapters.notifications import send_telegram_alert
from app.adapters.suppliers import BaseSupplierAdapter, MockSupplierAdapter
from app.config import get_settings
from app.db.database import SessionLocal, init_db
from app.db.models import AlertLog, Order, Product
from app.engines.pricing_engine import MarketChannel, evaluate_reverse_margin_lock


def sync_inventory_and_prices(
    db: Session,
    adapter: BaseSupplierAdapter | None = None,
) -> dict[str, Any]:
    """2-hour inventory & price synchronization loop."""
    settings = get_settings()
    supplier = adapter or MockSupplierAdapter()
    products = db.query(Product).all()

    low_stock_events = []
    margin_lock_events = []

    for product in products:
        snapshot = supplier.fetch_stock_and_price(
            product.supplier_name, product.supplier_product_code
        )
        if not snapshot:
            continue

        product.stock_qty = snapshot.stock_qty

        # Condition 1: Low stock threshold (< 5)
        if snapshot.stock_qty < settings.low_stock_out_of_stock_threshold:
            if product.status != "OUT_OF_STOCK":
                product.status = "OUT_OF_STOCK"
                title = f"재고 부족 자동 품절 전환: {product.product_name}"
                msg = (
                    f"공급처: {product.supplier_name} ({product.supplier_product_code})\n"
                    f"현재 재고: {snapshot.stock_qty}개 (기준 {settings.low_stock_out_of_stock_threshold}개 미만)\n"
                    f"조치: 스마트스토어/쿠팡 일시 품절 처리 완료"
                )
                dispatch = send_telegram_alert(title=title, message=msg, severity="CRITICAL")
                db.add(
                    AlertLog(
                        alert_type="LOW_STOCK",
                        severity="CRITICAL",
                        product_id=product.id,
                        title=title,
                        message=msg,
                        telegram_sent=dispatch.success,
                    )
                )
                low_stock_events.append({"product_id": product.id, "stock": snapshot.stock_qty})

        # Condition 2: Supply cost change & Reverse-margin check
        if (
            snapshot.supply_price != product.supply_price
            or snapshot.supply_shipping_fee != product.supply_shipping_fee
        ):
            lock_naver = evaluate_reverse_margin_lock(
                current_hook_price=product.hook_option_price,
                new_supply_price=snapshot.supply_price,
                new_supply_shipping_fee=snapshot.supply_shipping_fee,
                channel=MarketChannel.NAVER,
            )
            product.supply_price = snapshot.supply_price
            product.supply_shipping_fee = snapshot.supply_shipping_fee
            product.expected_margin_rate = lock_naver.current_margin_rate

            if lock_naver.is_locked:
                if lock_naver.recommended_action == "AUTO_REPRICE":
                    product.hook_option_price = lock_naver.recommended_hook_price
                    product.main_option_price = lock_naver.recommended_main_price
                    product.expected_margin_rate = 25.0
                else:
                    product.status = "HALTED"

                title = f"역마진 방어 락 발동: {product.product_name}"
                msg = lock_naver.warning_message or "순마진율 18% 미만 감지"
                dispatch = send_telegram_alert(title=title, message=msg, severity="CRITICAL")
                db.add(
                    AlertLog(
                        alert_type="REVERSE_MARGIN",
                        severity="CRITICAL",
                        product_id=product.id,
                        title=title,
                        message=msg,
                        telegram_sent=dispatch.success,
                    )
                )
                margin_lock_events.append({"product_id": product.id, "action": lock_naver.recommended_action})

    db.commit()
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_checked": len(products),
        "low_stock_events": low_stock_events,
        "margin_lock_events": margin_lock_events,
    }


def collect_and_place_orders(
    db: Session,
    adapter: BaseSupplierAdapter | None = None,
) -> dict[str, Any]:
    """10:00 & 14:00 daily order placement loop."""
    supplier = adapter or MockSupplierAdapter()
    new_orders = db.query(Order).filter(Order.order_status == "NEW").all()
    ordered_ids = []

    for o in new_orders:
        payload = {
            "market_order_id": o.market_order_id,
            "product_id": o.product_id,
            "qty": o.qty,
            "option_type": o.option_type,
            "customer_name": o.customer_name,
            "shipping_address": o.shipping_address,
        }
        res = supplier.place_purchase_order(payload)
        if res.get("status") == "ACCEPTED":
            o.order_status = "ORDERED"
            ordered_ids.append(o.market_order_id)

    db.commit()
    telegram_sent = False
    if ordered_ids:
        total_rev = sum(o.sale_amount for o in new_orders if o.market_order_id in ordered_ids)
        total_profit = sum(o.net_profit for o in new_orders if o.market_order_id in ordered_ids)
        dispatch = send_telegram_alert(
            title=f"자동 발주 전송 완료 ({len(ordered_ids)}건)",
            message=(
                f"🧾 주문번호: {', '.join(ordered_ids[:5])}\n"
                f"💰 총 매출액: {total_rev:,}원 / 예상 순이익: {total_profit:,}원\n"
                f"👉 발주 관제: https://babting22.github.io/ruahpick-autocommerce/cs-orders/"
            ),
            severity="SUCCESS",
        )
        telegram_sent = dispatch.success
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "processed_count": len(ordered_ids),
        "ordered_ids": ordered_ids,
        "telegram_notified": telegram_sent,
    }


def sync_tracking_and_ship(
    db: Session,
    adapter: BaseSupplierAdapter | None = None,
) -> dict[str, Any]:
    """17:00 daily tracking sync and shipping dispatch loop."""
    supplier = adapter or MockSupplierAdapter()
    pending_shipments = db.query(Order).filter(Order.order_status == "ORDERED").all()
    shipped_ids = []

    for o in pending_shipments:
        tracking = supplier.fetch_tracking_number(f"PO-{o.market_order_id}")
        if tracking:
            o.tracking_number = tracking
            o.order_status = "SHIPPED"
            shipped_ids.append(o.market_order_id)

    db.commit()
    telegram_sent = False
    if shipped_ids:
        tracking_lines = [
            f"• {o.market_order_id}: {o.tracking_number}"
            for o in pending_shipments
            if o.market_order_id in shipped_ids
        ][:5]
        dispatch = send_telegram_alert(
            title=f"송장 자동 등록 및 출고 완료 ({len(shipped_ids)}건)",
            message=(
                "\n".join(tracking_lines)
                + "\n👉 배송 관제: https://babting22.github.io/ruahpick-autocommerce/cs-orders/"
            ),
            severity="INFO",
        )
        telegram_sent = dispatch.success
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "shipped_count": len(shipped_ids),
        "shipped_ids": shipped_ids,
        "telegram_notified": telegram_sent,
    }


def expire_unapproved_midnight_products(
    db: Session,
) -> dict[str, Any]:
    """Pre-sourcing 00:00 KST cleanup: keep ONLY currently selling (ACTIVE) products.

    Deletes every non-ACTIVE product (PENDING, HALTED, OUT_OF_STOCK, EXPIRED) cleanly
    before the new midnight sourcing engine runs. Items linked to historical orders are
    archived as EXPIRED (hidden from product list) so settlement history stays intact.
    """
    from datetime import datetime, timedelta, timezone
    from app.db.models import ProductContent

    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    kst_today_midnight = kst_now.replace(hour=0, minute=0, second=0, microsecond=0)

    non_active = db.query(Product).filter(Product.status != "ACTIVE").all()
    order_linked_ids = {
        row[0]
        for row in db.query(Order.product_id).filter(Order.product_id.isnot(None)).distinct().all()
    }

    deleted_count = 0
    archived_count = 0

    for prod in non_active:
        if prod.id in order_linked_ids:
            if prod.status != "EXPIRED":
                prod.status = "EXPIRED"
                archived_count += 1
        else:
            db.query(AlertLog).filter(AlertLog.product_id == prod.id).update(
                {AlertLog.product_id: None}, synchronize_session=False
            )
            db.query(ProductContent).filter(ProductContent.product_id == prod.id).delete(
                synchronize_session=False
            )
            db.delete(prod)
            deleted_count += 1

    db.commit()

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "kst_midnight": kst_today_midnight.isoformat(),
        "deleted_count": deleted_count,
        "archived_count": archived_count,
        "expired_count": deleted_count + archived_count,
    }


def run_midnight_auto_sourcing_cycle(
    db: Session,
    trigger_type: str = "AUTO_MIDNIGHT_KST",
    keywords: list[str] | None = None,
) -> dict[str, Any]:
    """Daily 00:00 KST automated lifecycle:
    1. Expire unapproved PENDING products from previous days.
    2. Select criteria-matching daily keywords (blue ocean + high-margin niches).
    3. Run full sourcing pipeline (domestic only, <10 sellers, <=70% retail price, >=25% margin).
    4. Persist schedule metadata & record dashboard audit log.
    """
    from app.engines.sourcing_engine import (
        run_sourcing_pipeline,
        select_criteria_matching_keywords,
    )

    expire_res = expire_unapproved_midnight_products(db)
    expired_count = int(expire_res.get("expired_count", 0))

    target_keywords = [k.strip() for k in (keywords or []) if k and k.strip()]
    if not target_keywords:
        target_keywords = select_criteria_matching_keywords()

    sourcing_res = run_sourcing_pipeline(
        db=db,
        keywords=target_keywords,
        record_schedule_state=True,
        trigger_type=trigger_type,
        expired_count=expired_count,
    )

    db.add(
        AlertLog(
            alert_type="MIDNIGHT_SOURCING",
            severity="INFO",
            title=f"자정(KST 00:00) 자동 소싱 완료 ({sourcing_res['approved_count']}건 신규 통과)",
            message=(
                f"검색 키워드: {', '.join(target_keywords)}\n"
                f"전일 미승인 만료: {expired_count}건 / 스캔: {sourcing_res['total_scanned']}건 / "
                f"통과: {sourcing_res['approved_count']}건 / 자동 폐기: {sourcing_res['rejected_count']}건"
            ),
            telegram_sent=bool(sourcing_res.get("telegram_notified")),
        )
    )
    db.commit()

    return {
        "expired": expire_res,
        "sourcing": sourcing_res,
        "schedule_state": sourcing_res.get("schedule_state"),
    }


_ACTIVE_SCHEDULER: BackgroundScheduler | None = None
_CATCHUP_LOCK = threading.Lock()


def get_active_scheduler() -> BackgroundScheduler | None:
    return _ACTIVE_SCHEDULER


def run_catchup_if_missed_today(
    trigger_type: str = "CATCHUP_MISSED_MIDNIGHT",
) -> dict[str, Any] | None:
    """Safety net: if today's KST 00:00 cycle was missed, run it at most ONCE per KST day.

    Checks BOTH local state file and persistent DB (AlertLog) so Render container
    restarts / redeploys / sleep-wake cycles never trigger duplicate runs or Telegram reports.
    """
    from app.engines.sourcing_engine import needs_today_midnight_catchup

    with _CATCHUP_LOCK:
        with SessionLocal() as db:
            if not needs_today_midnight_catchup(db=db):
                return None
            return run_midnight_auto_sourcing_cycle(db, trigger_type=trigger_type)


def start_scheduler():
    """Start APScheduler background jobs pinned to Asia/Seoul (KST) with missed-midnight catch-up."""
    global _ACTIVE_SCHEDULER
    if _ACTIVE_SCHEDULER is not None and _ACTIVE_SCHEDULER.running:
        return _ACTIVE_SCHEDULER

    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    init_db()

    def job_sync_inv():
        with SessionLocal() as db:
            sync_inventory_and_prices(db)

    def job_orders():
        with SessionLocal() as db:
            collect_and_place_orders(db)

    def job_tracking():
        with SessionLocal() as db:
            sync_tracking_and_ship(db)

    def job_midnight_auto_sourcing():
        from app.engines.sourcing_engine import needs_today_midnight_catchup

        with _CATCHUP_LOCK:
            with SessionLocal() as db:
                if not needs_today_midnight_catchup(db=db):
                    return
                run_midnight_auto_sourcing_cycle(db, trigger_type="AUTO_MIDNIGHT_KST")

    def job_startup_catchup():
        run_catchup_if_missed_today(trigger_type="CATCHUP_MISSED_MIDNIGHT")

    def job_sleep_catchup_guard():
        run_catchup_if_missed_today(trigger_type="CATCHUP_AFTER_SLEEP")

    scheduler.add_job(job_sync_inv, "interval", hours=2, id="job_sync_inv", replace_existing=True)
    scheduler.add_job(job_orders, "cron", hour="10,14", minute=0, id="job_orders", replace_existing=True)
    scheduler.add_job(job_tracking, "cron", hour=17, minute=0, id="job_tracking", replace_existing=True)
    scheduler.add_job(
        job_midnight_auto_sourcing,
        "cron",
        hour=0,
        minute=0,
        id="job_midnight_auto_sourcing",
        replace_existing=True,
        coalesce=True,
        misfire_grace_time=43200,  # 12-hour grace window for brief PC sleep
    )
    # On production cloud (Render Free Tier), GitHub Actions triggers KST 00:00 once daily.
    # Avoid firing startup catch-up on every container redeploy/wake; keep it for local PC mode only.
    if get_settings().app_env != "production":
        scheduler.add_job(
            job_sleep_catchup_guard,
            "interval",
            minutes=30,
            id="job_midnight_catchup_guard",
            replace_existing=True,
            coalesce=True,
        )
        scheduler.add_job(
            job_startup_catchup,
            "date",
            run_date=datetime.now(timezone.utc) + timedelta(seconds=5),
            id="job_midnight_startup_catchup",
            replace_existing=True,
        )

    scheduler.start()
    _ACTIVE_SCHEDULER = scheduler
    return scheduler
