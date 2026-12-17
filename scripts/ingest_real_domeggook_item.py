"""Register the real Domeggook item into our database and generate full content assets."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db
from app.db.models import Product, ProductRaw
from app.engines.pricing_engine import build_multi_channel_pricing
from app.engines.sourcing_engine import evaluate_candidate
from app.engines.content_generator import generate_and_save_content
from app.adapters.suppliers import SupplierCandidate


def ingest_real_domeggook_product():
    init_db()
    db = SessionLocal()
    try:
        # Real product info extracted from https://www.domeggook.com/70493608
        candidate = SupplierCandidate(
            supplier_name="도매꾹",
            supplier_product_code="DOME-70493608",
            raw_name="초록지음 노지 귤 5kg 랜덤과 제철과일 제주 직송 고당도 겨울과일",
            category="농산물/과일",
            supply_price=15150,  # Real price from Domeggook (15,150원)
            supply_shipping_fee=3000,
            stock_qty=500,  # Farm direct seasonal stock
            kc_cert_number=None,  # Food/produce does not require industrial KC
            image_urls=[
                "https://cdn1.domeggook.com/upload/item/2026/12/11/1796977046227784568495E1E61D12AA/1796977046227784568495E1E61D12AA_img_330?hash=7081ed982202be57ff4392e15e997323",
            ],
            specs={
                "품명 및 중량": "제주 서귀포 노지감귤 5kg (랜덤혼합과)",
                "원산지": "국내산 (제주특별자치도 서귀포시)",
                "보관방법": "수령 즉시 통풍이 잘되는 서늘한 곳 또는 냉장 보관",
                "당도": "평균 11~12 Brix 이상 고당도 선별",
                "특징": "강제 착색·왁스 코팅 없는 자연 그대로 수확한 산지 직송 노지귤",
            },
            trend_keyword="제주노지귤5kg",
        )

        decision = evaluate_candidate(candidate)
        print("Sourcing decision passed:", decision.passed)
        if not decision.passed:
            print("Rejection reasons:", decision.reject_reasons)
            return

        plans = build_multi_channel_pricing(
            supply_price=candidate.supply_price,
            supply_shipping_fee=candidate.supply_shipping_fee,
            target_margin_rate=25.0,
        )

        existing = (
            db.query(Product)
            .filter(Product.supplier_product_code == candidate.supplier_product_code)
            .first()
        )
        if existing:
            p = existing
            p.product_name = candidate.raw_name
            p.supply_price = candidate.supply_price
            p.supply_shipping_fee = candidate.supply_shipping_fee
            p.hook_option_price = decision.naver_hook_price
            p.main_option_price = decision.naver_main_price
            p.expected_margin_rate = decision.expected_margin_rate
            p.channel_prices = {k: v.to_dict() for k, v in plans.items()}
            p.specs = candidate.specs
            p.image_urls = candidate.image_urls
            p.status = "ACTIVE"
        else:
            p = Product(
                supplier_name=candidate.supplier_name,
                supplier_product_code=candidate.supplier_product_code,
                product_name=candidate.raw_name,
                category=candidate.category,
                supply_price=candidate.supply_price,
                supply_shipping_fee=candidate.supply_shipping_fee,
                hook_option_price=decision.naver_hook_price,
                main_option_price=decision.naver_main_price,
                expected_margin_rate=decision.expected_margin_rate,
                stock_qty=candidate.stock_qty,
                kc_cert_number=candidate.kc_cert_number,
                channel_prices={k: v.to_dict() for k, v in plans.items()},
                specs=candidate.specs,
                image_urls=candidate.image_urls,
                status="ACTIVE",
            )
            db.add(p)

        db.commit()
        db.refresh(p)

        print(f"Product Registered Successfully: ID={p.id}")
        print(f"Naver Hook Option (5kg 1박스): {p.hook_option_price:,}원 (마진 {p.expected_margin_rate:.1f}%)")
        print(f"Naver Main Option (5kg 1+1 합배송 10kg): {p.main_option_price:,}원")

        # Now trigger full Gemini AI copy & 5-step HTML & 15s shortform script generation!
        print("Calling Gemini API for 5-step HTML detail page & 15s shortform script...")
        content_res = generate_and_save_content(db, p, dispatch_webhook=False)
        print("Content Generation Engine Mode:", content_res.get("engine_mode"))
        print("SEO Title:", content_res.get("seo_title"))
        print("Shortform Hook (0~3s):", content_res.get("shortform_script", {}).get("hook_0_3s"))
        print("Shortform Body (3~12s):", content_res.get("shortform_script", {}).get("body_3_12s"))
        print("Shortform CTA (12~15s):", content_res.get("shortform_script", {}).get("cta_12_15s"))

    finally:
        db.close()


if __name__ == "__main__":
    ingest_real_domeggook_product()
