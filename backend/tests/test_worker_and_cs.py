"""Phase 4 Unit Tests: Module 4 Worker, Module 6 CS Agent, and Telegram Alerts."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.adapters.notifications import send_telegram_alert
from app.adapters.suppliers import MockSupplierAdapter, SupplierStockSnapshot
from app.db.database import Base
from app.db.models import AlertLog, CSTicket, Order, Product
from app.engines.cs_agent import classify_and_handle_inquiry, process_and_record_inquiry
from app.engines.pricing_engine import build_multi_channel_pricing
from app.engines.order_inventory_worker import (
    collect_and_place_orders,
    sync_inventory_and_prices,
    sync_tracking_and_ship,
)


def _make_memory_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, future=True)()


def _seed_test_product_and_order(db):
    plans = build_multi_channel_pricing(10000, 3000)
    p = Product(
        supplier_name="도매매",
        supplier_product_code="DM-TEST-001",
        product_name="테스트 탁상용 미니 가습기",
        category="전기용품",
        supply_price=10000,
        supply_shipping_fee=3000,
        hook_option_price=plans["NAVER"].hook_option.sale_price,
        main_option_price=plans["NAVER"].main_option.sale_price,
        expected_margin_rate=25.0,
        stock_qty=50,
        kc_cert_number="KC-TEST-1234",
        status="ACTIVE",
    )
    db.add(p)
    db.commit()
    db.refresh(p)

    o = Order(
        market_name="NAVER",
        market_order_id="NAV-ORD-9999",
        product_id=p.id,
        option_type="HOOK",
        qty=1,
        sale_amount=p.hook_option_price,
        cost_amount=p.supply_price + p.supply_shipping_fee,
        market_fee=round(p.hook_option_price * 0.058),
        net_profit=round(p.hook_option_price * 0.25),
        order_status="NEW",
    )
    db.add(o)
    db.commit()
    db.refresh(o)
    return p, o


class TestOrderInventoryWorkerPhase4:
    def test_low_stock_triggers_out_of_stock_and_alert(self):
        db = _make_memory_session()
        p, _ = _seed_test_product_and_order(db)

        adapter = MockSupplierAdapter()
        # Stock drops to 3 (< 5)
        adapter.set_snapshot_override(
            SupplierStockSnapshot(
                supplier_name=p.supplier_name,
                supplier_product_code=p.supplier_product_code,
                stock_qty=3,
                supply_price=p.supply_price,
                supply_shipping_fee=p.supply_shipping_fee,
            )
        )

        res = sync_inventory_and_prices(db, adapter=adapter)
        assert len(res["low_stock_events"]) == 1

        db.refresh(p)
        assert p.status == "OUT_OF_STOCK"
        assert p.stock_qty == 3

        alert = db.query(AlertLog).filter(AlertLog.product_id == p.id).first()
        assert alert is not None
        assert alert.alert_type == "LOW_STOCK"

    def test_reverse_margin_lock_on_supply_price_increase(self):
        db = _make_memory_session()
        p, _ = _seed_test_product_and_order(db)

        adapter = MockSupplierAdapter()
        # Supply price increases from 10,000 -> 12,000 (margin dips below 18%)
        adapter.set_snapshot_override(
            SupplierStockSnapshot(
                supplier_name=p.supplier_name,
                supplier_product_code=p.supplier_product_code,
                stock_qty=50,
                supply_price=12000,
                supply_shipping_fee=3000,
            )
        )

        res = sync_inventory_and_prices(db, adapter=adapter)
        assert len(res["margin_lock_events"]) == 1

        db.refresh(p)
        assert p.supply_price == 12000
        assert p.expected_margin_rate >= 18.0 or p.status == "HALTED"

    def test_order_to_shipping_full_lifecycle(self):
        db = _make_memory_session()
        p, o = _seed_test_product_and_order(db)
        adapter = MockSupplierAdapter()

        # Step 1: Collect & place orders (NEW -> ORDERED)
        res1 = collect_and_place_orders(db, adapter=adapter)
        assert res1["processed_count"] == 1
        db.refresh(o)
        assert o.order_status == "ORDERED"

        # Step 2: Tracking sync (ORDERED -> SHIPPED)
        res2 = sync_tracking_and_ship(db, adapter=adapter)
        assert res2["shipped_count"] == 1
        db.refresh(o)
        assert o.order_status == "SHIPPED"
        assert o.tracking_number is not None
        assert o.tracking_number.startswith("6824")


class TestCSAgentAndTelegramPhase4:
    def test_shipping_inquiry_auto_reply_with_tracking(self):
        db = _make_memory_session()
        p, o = _seed_test_product_and_order(db)
        o.order_status = "SHIPPED"
        o.tracking_number = "682499998888"
        db.commit()

        res = classify_and_handle_inquiry(
            customer_message="배송 언제 오나요? 송장 조회 부탁드려요.",
            market_order_id=o.market_order_id,
            db=db,
        )
        assert res.handling_mode == "AUTO_REPLIED"
        assert res.category == "SHIPPING_INQUIRY"
        assert "682499998888" in res.auto_reply_text
        assert res.is_urgent is False

    def test_exchange_return_auto_reply(self):
        res = classify_and_handle_inquiry(
            customer_message="단순 변심으로 반품하고 싶습니다.",
        )
        assert res.handling_mode == "AUTO_REPLIED"
        assert res.category == "EXCHANGE_RETURN"
        assert "수령 후 7일 이내" in res.auto_reply_text

    def test_urgent_claim_with_attachment_and_dispute_keyword(self):
        res = classify_and_handle_inquiry(
            customer_message="상자가 찢어져서 완전히 깨졌습니다. 소보원에 신고할게요.",
            has_attachment=True,
            delay_days=4,
        )
        assert res.handling_mode == "ESCALATED"
        assert res.category == "URGENT_CLAIM"
        assert res.auto_reply_text is None
        assert res.is_urgent is True
        assert "첨부 사진" in res.escalation_reason
        assert "소보원" in res.escalation_reason
        assert "지연 4일" in res.escalation_reason

    def test_process_and_record_inquiry_triggers_telegram_alert(self):
        db = _make_memory_session()
        summary = process_and_record_inquiry(
            db=db,
            market_name="COUPANG",
            market_order_id="COU-ERR-111",
            customer_message="제품이 부패되어 변질되었습니다. 환불 안 해주면 고소합니다.",
            has_attachment=True,
            delay_days=3,
        )
        assert summary["decision"]["handling_mode"] == "ESCALATED"
        assert summary["telegram_notified"] is True

        ticket = db.query(CSTicket).filter(CSTicket.id == summary["ticket_id"]).first()
        assert ticket is not None
        # 2단계, 3단계 자동화 반영으로 자동 처리 완료(RESOLVED_AUTO) 상태가 됨
        assert ticket.status in ("ESCALATED", "RESOLVED_AUTO")
        assert ticket.telegram_notified is True

        alert = db.query(AlertLog).filter(AlertLog.alert_type == "URGENT_CS").first()
        assert alert is not None
        assert "긴급 CS" in alert.title
