"""Seed realistic demo products, orders, ad spends, contents, alerts, and CS tickets."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

# Ensure backend package is importable when executed from workspace root
BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db
from app.db.models import AdSpend, AlertLog, CSTicket, Order, Product
from app.engines.content_generator import generate_and_save_content
from app.engines.pricing_engine import (
    MarketChannel,
    build_multi_channel_pricing,
    calculate_profit_breakdown,
)
from app.engines.sourcing_engine import run_sourcing_pipeline


def seed_all() -> None:
    init_db()
    db = SessionLocal()
    try:
        if db.query(Product).count() == 0:
            run_sourcing_pipeline(db, keywords=["겨울생활용품"])

        products = db.query(Product).all()
        if not products:
            return

        # Promote first 2 products to ACTIVE and generate 5-step detail HTML + shortform
        for idx, prod in enumerate(products):
            if idx < 2:
                prod.status = "ACTIVE"
            if prod.content is None:
                generate_and_save_content(db, prod, dispatch_webhook=False)

        # Add one low-stock risk product and one reverse-margin alert product for dashboard visibility
        if not db.query(Product).filter(Product.supplier_product_code == "DM-RISK-LOWSTOCK").first():
            plans = build_multi_channel_pricing(7200, 3000)
            low_stock = Product(
                supplier_name="도매매",
                supplier_product_code="DM-RISK-LOWSTOCK",
                product_name="접이식 실리콘 주방 배수구 거름망 3P",
                category="생활용품",
                supply_price=7200,
                supply_shipping_fee=3000,
                hook_option_price=plans["NAVER"].hook_option.sale_price,
                main_option_price=plans["NAVER"].main_option.sale_price,
                expected_margin_rate=plans["NAVER"].hook_option.net_margin_rate,
                stock_qty=3,
                kc_cert_number="CB061H9981-2026",
                channel_prices={k: v.to_dict() for k, v in plans.items()},
                specs={"재질": "식품용 실리콘", "구성": "3개입"},
                status="OUT_OF_STOCK",
            )
            db.add(low_stock)
            db.flush()
            db.add(
                AlertLog(
                    alert_type="LOW_STOCK",
                    severity="CRITICAL",
                    product_id=low_stock.id,
                    title=f"품절 임박 자동 품절 처리: {low_stock.product_name}",
                    message="도매매 실시간 재고가 3개(기준 5개 미만)로 감지되어 스마트스토어/쿠팡 일시 품절 API를 호출했습니다.",
                    telegram_sent=True,
                )
            )

        if not db.query(Product).filter(Product.supplier_product_code == "OC-RISK-MARGIN").first():
            plans = build_multi_channel_pricing(12000, 3000)
            margin_risk = Product(
                supplier_name="온채널",
                supplier_product_code="OC-RISK-MARGIN",
                product_name="자동 센서 LED 현관 무드등 충전식",
                category="전기용품",
                supply_price=14500,  # Cost spiked from 12,000 -> 14,500
                supply_shipping_fee=3000,
                hook_option_price=plans["NAVER"].hook_option.sale_price,
                main_option_price=plans["NAVER"].main_option.sale_price,
                expected_margin_rate=14.2,
                stock_qty=88,
                kc_cert_number="XU109921-26003B",
                channel_prices={k: v.to_dict() for k, v in plans.items()},
                specs={"배터리": "1200mAh", "센서": "인체감지 120도"},
                status="HALTED",
            )
            db.add(margin_risk)
            db.flush()
            db.add(
                AlertLog(
                    alert_type="REVERSE_MARGIN",
                    severity="CRITICAL",
                    product_id=margin_risk.id,
                    title=f"역마진 방어 락 발동 (14.2%): {margin_risk.product_name}",
                    message="공급가가 12,000원 → 14,500원으로 인상되어 순마진율이 18% 미만으로 하락했습니다. 상태를 HALTED(판매중지)로 전환했습니다.",
                    telegram_sent=True,
                )
            )

        db.commit()

        # Seed 14 days of realistic Naver & Coupang orders
        active_products = db.query(Product).filter(Product.status == "ACTIVE").all()
        if db.query(Order).count() == 0 and active_products:
            now = datetime.now(timezone.utc)
            for day_offset in range(13, -1, -1):
                order_dt = now - timedelta(days=day_offset)
                for idx, market in enumerate([MarketChannel.NAVER, MarketChannel.COUPANG]):
                    prod = active_products[(day_offset + idx) % len(active_products)]
                    option_type = "MAIN" if (day_offset + idx) % 3 != 0 else "HOOK"
                    ch_info = (prod.channel_prices or {}).get(market.value, {})
                    if option_type == "MAIN":
                        sale_price = ch_info.get("main_option", {}).get("sale_price", prod.main_option_price)
                        cost_amount = (prod.supply_price * 2) + prod.supply_shipping_fee
                    else:
                        sale_price = ch_info.get("hook_option", {}).get("sale_price", prod.hook_option_price)
                        cost_amount = prod.supply_price + prod.supply_shipping_fee

                    bd = calculate_profit_breakdown(sale_price, cost_amount, market)
                    settle_delta = 3 if market == MarketChannel.NAVER else 14
                    status = "DELIVERED" if day_offset >= 3 else ("SHIPPED" if day_offset >= 1 else "NEW")
                    tracking = f"6824{10000000 + day_offset * 10 + idx}" if status in ("SHIPPED", "DELIVERED") else None

                    db.add(
                        Order(
                            market_name=market.value,
                            market_order_id=f"{market.value[:3]}-202612{14 - day_offset:02d}-{idx + 1:03d}",
                            product_id=prod.id,
                            option_type=option_type,
                            qty=1,
                            sale_amount=sale_price,
                            cost_amount=cost_amount,
                            market_fee=bd.market_fee,
                            net_profit=bd.net_profit,
                            tracking_number=tracking,
                            customer_name=["김민수", "이서연", "박지훈", "최유진"][(day_offset + idx) % 4],
                            shipping_address="서울특별시 강남구 테헤란로 123",
                            order_status=status,
                            settlement_expected_date=(order_dt.date() + timedelta(days=settle_delta)),
                            created_at=order_dt,
                        )
                    )

            # Seed daily ad spends
            for day_offset in range(13, -1, -1):
                d = date.today() - timedelta(days=day_offset)
                db.add(AdSpend(spend_date=d, market_name="NAVER", amount=8500, memo="네이버 쇼핑검색광고"))
                db.add(AdSpend(spend_date=d, market_name="COUPANG", amount=6500, memo="쿠팡 매출최적화 광고"))

        if db.query(CSTicket).count() == 0:
            db.add(
                CSTicket(
                    market_name="NAVER",
                    market_order_id="NAV-20261213-001",
                    customer_message="어제 주문했는데 배송 언제 도착하나요? 송장번호 알 수 있을까요?",
                    has_attachment=False,
                    delay_days=0,
                    category="SHIPPING_INQUIRY",
                    handling_mode="AUTO_REPLIED",
                    auto_reply_text="안녕하세요 고객님! 주문하신 상품은 출고 완료되었으며 송장번호 [682410000010]으로 배송 조회 가능합니다. 평균 1~2영업일 내 수령 예정입니다.",
                    status="RESOLVED",
                )
            )
            db.add(
                CSTicket(
                    market_name="COUPANG",
                    market_order_id="COU-20261210-002",
                    customer_message="배송이 4일째 지연되고 있고 박스가 찢어져서 파손된 사진 첨부합니다. 환불 안 해주면 소보원 신고하겠습니다.",
                    has_attachment=True,
                    attachment_description="파손된 제품 사진 2장 첨부",
                    delay_days=4,
                    category="URGENT_CLAIM",
                    handling_mode="ESCALATED",
                    escalation_reason="파손 사진 첨부 + 배송 지연 4일(기준 3일 이상) + 법적/환불 분쟁 키워드 감지",
                    telegram_notified=True,
                    status="ESCALATED",
                )
            )

        db.commit()
        print("Demo data seeded successfully.")
    finally:
        db.close()


if __name__ == "__main__":
    seed_all()
