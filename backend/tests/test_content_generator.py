"""Phase 2 Unit Tests: Module 3 Detail Page HTML, Shortform JSON, Excel Export & SNS Webhook."""

from io import BytesIO

import httpx
import openpyxl
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.adapters.notifications import dispatch_sns_webhook
from app.db.database import Base
from app.db.models import Product, ProductContent
from app.engines.content_generator import (
    export_products_to_excel,
    generate_and_save_content,
    generate_copy_with_gemini,
    render_5step_detail_html,
)
from app.engines.pricing_engine import build_multi_channel_pricing


def _make_memory_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, future=True)()


def _create_sample_product(db, product_name: str = "초음파 무선 가습기 1.5L") -> Product:
    plans = build_multi_channel_pricing(11500, 3000)
    prod = Product(
        supplier_name="도매매",
        supplier_product_code="DM-2026-001",
        product_name=product_name,
        category="전기용품",
        supply_price=11500,
        supply_shipping_fee=3000,
        hook_option_price=plans["NAVER"].hook_option.sale_price,
        main_option_price=plans["NAVER"].main_option.sale_price,
        expected_margin_rate=plans["NAVER"].hook_option.net_margin_rate,
        stock_qty=180,
        kc_cert_number="XU102938-25001A",
        channel_prices={k: v.to_dict() for k, v in plans.items()},
        specs={"용량": "1.5L", "소음": "28dB 저소음", "충전": "USB-C"},
        image_urls=["https://example.com/humidifier.jpg"],
        status="ACTIVE",
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)
    return prod


class TestContentGeneratorPhase2:
    def test_5step_html_structure_and_xss_escaping(self):
        db = _make_memory_session()
        prod = _create_sample_product(db, product_name="테스트 <script>alert(1)</script> 가습기")

        payload, mode = generate_copy_with_gemini(prod, api_key="")
        assert mode == "OFFLINE_FALLBACK"
        assert len(payload.usps) == 3
        assert payload.shortform_script.duration_seconds == 15
        assert payload.shortform_script.hook_0_3s
        assert payload.shortform_script.body_3_12s
        assert payload.shortform_script.cta_12_15s
        assert len(payload.card_news) >= 4

        html = render_5step_detail_html(prod, payload)
        # Verify all 5 standardized modules exist
        assert 'id="section-1-hook"' in html
        assert 'id="section-2-usp"' in html
        assert 'id="section-3-spec-options"' in html
        assert 'id="section-4-faq"' in html
        assert 'id="section-5-policy"' in html
        assert "XU102938-25001A" in html
        # Verify Jinja2 autoescape prevented raw <script> injection
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_generate_and_save_persists_to_db(self):
        db = _make_memory_session()
        prod = _create_sample_product(db)

        result = generate_and_save_content(db, prod, dispatch_webhook=True)
        assert result["product_id"] == prod.id
        assert result["webhook_result"]["mode"] == "DRY_RUN"
        assert result["webhook_result"]["success"] is True

        saved = db.query(ProductContent).filter(ProductContent.product_id == prod.id).first()
        assert saved is not None
        assert "section-1-hook" in saved.detail_html
        assert saved.shortform_script["duration_seconds"] == 15
        assert len(saved.card_news) >= 4

    def test_excel_export_sabangnet_and_flexg_profiles(self, tmp_path):
        db = _make_memory_session()
        prod = _create_sample_product(db)
        generate_and_save_content(db, prod)
        content = db.query(ProductContent).filter(ProductContent.product_id == prod.id).first()

        for profile, expected_sheet in [
            ("SABANGNET", "사방넷_상품일괄등록"),
            ("FLEXG", "플렉스지_일괄업로드"),
        ]:
            out_file = tmp_path / f"export_{profile.lower()}.xlsx"
            raw_bytes = export_products_to_excel([(prod, content)], profile=profile, output_path=out_file)
            assert out_file.exists()
            assert len(raw_bytes) > 1000

            wb = openpyxl.load_workbook(BytesIO(raw_bytes))
            assert wb.sheetnames == [expected_sheet]
            ws = wb[expected_sheet]
            assert ws.max_row == 2  # header + 1 product row
            row_values = [cell.value for cell in ws[2]]
            assert "DM-2026-001" in row_values
            assert "무료배송" in row_values
            assert "XU102938-25001A" in row_values
            assert any("section-1-hook" in str(v) for v in row_values)

    def test_sns_webhook_live_http_dispatch_with_mock_transport(self):
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = request.read().decode("utf-8")
            return httpx.Response(200, json={"accepted": True})

        transport = httpx.MockTransport(handler)
        with httpx.Client(transport=transport) as client:
            res = dispatch_sns_webhook(
                payload={"seo_title": "테스트 상품", "shortform_script": {"hook_0_3s": "후킹!"}},
                webhook_url="https://hooks.n8n.local/webhook/sns-publish",
                client=client,
            )

        assert res.mode == "LIVE"
        assert res.success is True
        assert res.status_code == 200
        assert captured["url"] == "https://hooks.n8n.local/webhook/sns-publish"
        assert "후킹!" in captured["body"]
