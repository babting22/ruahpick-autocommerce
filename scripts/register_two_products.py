"""Script to register 2 realistic, high-margin sourcable candidate products."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db
from app.db.models import Product, ProductRaw
from app.engines.pricing_engine import build_multi_channel_pricing
from app.engines.sourcing_engine import evaluate_candidate
from app.adapters.suppliers import SupplierCandidate


def register_two_products():
    init_db()
    db = SessionLocal()
    try:
        candidates = [
            SupplierCandidate(
                supplier_name="도매매",
                supplier_product_code="DM-TEST-HEATPAD",
                raw_name="그래핀 온열 탄소매트 1인용 전기요 전자파차단 물세탁 워셔블",
                category="전기용품",
                supply_price=16500,
                supply_shipping_fee=3000,
                stock_qty=240,
                kc_cert_number="HH071822-25001A",
                image_urls=[
                    "https://images.unsplash.com/photo-1584100936595-c0654b55a2e2?w=800",
                    "https://images.unsplash.com/photo-1540518614846-7ede433c4b69?w=800",
                ],
                specs={
                    "소재": "카본 그래핀 발열체 + 극세사 원단",
                    "온도조절": "3단계 스마트 온도 제어",
                    "사이즈": "150 x 70cm (싱글/1인용)",
                    "소비전력": "60W 초절전형",
                    "특징": "전자파 안심인증, 컨트롤러 분리 후 통세탁 가능",
                    "제조국": "한국 OEM",
                },
                trend_keyword="겨울온열매트",
            ),
            SupplierCandidate(
                supplier_name="온채널",
                supplier_product_code="OC-TEST-MOP",
                raw_name="원터치 셀프스탠딩 물걸레 밀대 청소기 극세사 패드 4P 세트",
                category="생활용품",
                supply_price=8900,
                supply_shipping_fee=3000,
                stock_qty=185,
                kc_cert_number="CB061R9981-2026",
                image_urls=[
                    "https://images.unsplash.com/photo-1581578731548-c64695cc6952?w=800",
                    "https://images.unsplash.com/photo-1527515637462-cff94eecc1ac?w=800",
                ],
                specs={
                    "헤드형태": "360도 회전 슬림 헤드 (구석 청소 용이)",
                    "기능": "원터치 핸즈프리 물짜기 레버 내장, 셀프 스탠딩 보관",
                    "구성품": "밀대 본체 1EA + 전용 극세사 패드 4EA",
                    "소재": "스테인리스 스틸 + 고강도 ABS + 마이크로파이버",
                },
                trend_keyword="원터치밀대청소기",
            ),
        ]

        created_products = []

        for c in candidates:
            decision = evaluate_candidate(c)
            print(f"[{c.supplier_name}] {c.raw_name} -> 필터 통과 여부: {decision.passed}")
            if not decision.passed:
                print(f"탈락 사유: {decision.reject_reasons}")
                continue

            plans = build_multi_channel_pricing(
                supply_price=c.supply_price,
                supply_shipping_fee=c.supply_shipping_fee,
                target_margin_rate=25.0,
            )

            # Upsert into Product
            existing = (
                db.query(Product)
                .filter(
                    Product.supplier_name == c.supplier_name,
                    Product.supplier_product_code == c.supplier_product_code,
                )
                .first()
            )
            if existing:
                p = existing
                p.product_name = c.raw_name
                p.supply_price = c.supply_price
                p.stock_qty = c.stock_qty
                p.hook_option_price = decision.naver_hook_price
                p.main_option_price = decision.naver_main_price
                p.expected_margin_rate = decision.expected_margin_rate
                p.channel_prices = {k: v.to_dict() for k, v in plans.items()}
                p.specs = c.specs
                p.image_urls = c.image_urls
                p.status = "ACTIVE"
            else:
                p = Product(
                    supplier_name=c.supplier_name,
                    supplier_product_code=c.supplier_product_code,
                    product_name=c.raw_name,
                    category=c.category,
                    supply_price=c.supply_price,
                    supply_shipping_fee=c.supply_shipping_fee,
                    hook_option_price=decision.naver_hook_price,
                    main_option_price=decision.naver_main_price,
                    expected_margin_rate=decision.expected_margin_rate,
                    stock_qty=c.stock_qty,
                    kc_cert_number=c.kc_cert_number,
                    channel_prices={k: v.to_dict() for k, v in plans.items()},
                    specs=c.specs,
                    image_urls=c.image_urls,
                    status="ACTIVE",
                )
                db.add(p)
            created_products.append(p)

        db.commit()
        for p in created_products:
            db.refresh(p)
            print(
                f"등록 성공: [{p.supplier_name}] {p.product_name} | "
                f"공급가: {p.supply_price:,}원 | 1번 미끼가: {p.hook_option_price:,}원 | "
                f"2번 주력가(1+1): {p.main_option_price:,}원 | 예상마진: {p.expected_margin_rate:.1f}%"
            )
    finally:
        db.close()


if __name__ == "__main__":
    register_two_products()
