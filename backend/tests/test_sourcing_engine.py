"""Phase 1 Unit Tests: Module 1 Sourcing & Fail-Safe Filtering Engine."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.adapters.suppliers import MockSupplierAdapter, SupplierCandidate
from app.db.database import Base
from app.db.models import Product, ProductRaw
from app.engines.sourcing_engine import (
    evaluate_candidate,
    find_banned_keyword_matches,
    load_banned_keywords,
    needs_today_midnight_catchup,
    run_sourcing_pipeline,
)


def _make_memory_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, future=True)()


class TestSourcingFailSafeRules:
    def test_passes_valid_candidate_with_kc_and_stock_over_50(self):
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DM-OK-1",
            raw_name="초음파 무선 미니 가습기 1.5L",
            category="전기용품",
            supply_price=11000,
            supply_shipping_fee=3000,
            stock_qty=50,
            kc_cert_number="XU102938-25001A",
            market_seller_count=3,  # 블루오션 3곳 판매중 (< 10)
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is True
        assert decision.reject_reasons == []
        assert decision.expected_margin_rate is not None
        assert decision.expected_margin_rate >= 10.0

    def test_rejects_low_stock_49(self):
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DM-LOW-STOCK",
            raw_name="접이식 캠핑 체어",
            category="캠핑용품",
            supply_price=10000,
            supply_shipping_fee=3000,
            stock_qty=49,
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is False
        assert any("재고 수량 부족" in r for r in decision.reject_reasons)

    def test_rejects_missing_kc_for_regulated_categories(self):
        for category in ["전기용품", "생활용품", "어린이제품"]:
            candidate = SupplierCandidate(
                supplier_name="온채널",
                supplier_product_code=f"OC-NO-KC-{category}",
                raw_name=f"테스트 {category} 상품",
                category=category,
                supply_price=8000,
                supply_shipping_fee=3000,
                stock_qty=100,
                kc_cert_number=None,
            )
            decision = evaluate_candidate(candidate)
            assert decision.passed is False
            assert any("KC 인증번호 누락" in r for r in decision.reject_reasons)

    def test_rejects_obfuscated_trademark_keywords(self):
        banned = load_banned_keywords()
        # Spacing / case / punctuation evasion attempts
        assert find_banned_keyword_matches("스 탠 리 스타일 텀블러", banned)
        assert find_banned_keyword_matches("N.i.k.e 스타일 운동화", banned)
        assert find_banned_keyword_matches("다이슨 호환 노즐", banned)

        candidate = SupplierCandidate(
            supplier_name="오너클랜",
            supplier_product_code="OW-IP-1",
            raw_name="스 탠 리 스타일 보냉 텀블러 1L",
            category="주방용품",
            supply_price=10000,
            supply_shipping_fee=3000,
            stock_qty=200,
        )
        decision = evaluate_candidate(candidate, banned_keywords=banned)
        assert decision.passed is False
        assert any("금칙어/상표권" in r for r in decision.reject_reasons)

    def test_rejects_when_market_benchmark_margin_below_10pct(self):
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DM-LOW-MARGIN",
            raw_name="저마진 생활 수납함",
            category="주방용품",
            supply_price=12000,
            supply_shipping_fee=3000,
            stock_qty=120,
            market_benchmark_price=17000,  # ~5% margin -> fail (< 10%)
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is False
        assert any("예상 순마진율 미달" in r for r in decision.reject_reasons)

    def test_rejects_over_competitive_red_ocean_product(self):
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DM-RED-OCEAN",
            raw_name="흔한 레드오션 스마트폰 거치대",
            category="생활용품",
            supply_price=5000,
            supply_shipping_fee=3000,
            stock_qty=100,
            kc_cert_number="CB061R1234-5001",
            market_seller_count=28,  # 28곳 판매중 -> 탈락 (기준 10곳 미만)
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is False
        assert any("경쟁 과열 레드오션" in r for r in decision.reject_reasons)

    def test_pipeline_persists_raw_and_master_products(self):
        db = _make_memory_session()
        summary = run_sourcing_pipeline(db, keywords=["겨울가습기"], adapter=MockSupplierAdapter())

        assert summary["total_scanned"] == 6
        assert summary["approved_count"] == 3
        assert summary["rejected_count"] == 3
        assert db.query(ProductRaw).count() == 6
        assert db.query(Product).count() == 3
        assert all(p.status == "PENDING" for p in db.query(Product).all())

    def test_rejects_ripoff_wholesale_more_expensive_than_smartstore(self):
        """도매매 공급가+배송비(12,650원)가 스마트스토어 소매가(6,500원)보다 비싼 바가지 상품 즉시 차단."""
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DOME-70522447",
            raw_name="극세사 똑딱이 어깨 무릎담요 겨울 캠핑 블랭킷",
            category="생활/디지털",
            supply_price=9650,
            supply_shipping_fee=3000,
            stock_qty=150,
            kc_cert_number="KC-SUPPLY-CERTIFIED",
            market_seller_count=4,
            market_benchmark_price=6500,  # 스마트스토어 실제 판매가
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is False
        assert any("바가지 공급가 차단" in r for r in decision.reject_reasons)

    def test_rejects_overpriced_wholesale_exceeding_82pct_of_retail(self):
        """매입총원가(15,000원)가 시중 소매가(17,500원)의 82%를 초과하면 가격 경쟁력 미달로 차단."""
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DM-OVER-82",
            raw_name="스텐 보온 텀블러 900ml",
            category="주방용품",
            supply_price=12000,
            supply_shipping_fee=3000,
            stock_qty=120,
            market_seller_count=3,
            market_benchmark_price=17500,
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is False
        assert any("가격 경쟁력 미달" in r for r in decision.reject_reasons)

    def test_passes_competitive_wholesale_with_healthy_retail_margin(self):
        """시중 소매가(25,000원) 대비 매입총원가(11,000원, 44%)로 마진 25% 이상 확보 시 정상 통과."""
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DM-GOOD-DEAL",
            raw_name="프리미엄 무선 미니 가습기",
            category="전기용품",
            supply_price=8000,
            supply_shipping_fee=3000,
            stock_qty=120,
            kc_cert_number="XU102938-25001A",
            market_seller_count=3,
            market_benchmark_price=25000,
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is True
        assert decision.reject_reasons == []
        assert decision.expected_margin_rate is not None
        assert decision.expected_margin_rate >= 10.0

    def test_midnight_catchup_detects_missed_kst_day_and_prevents_duplicates(self):
        from datetime import datetime

        today_kst = datetime(2026, 12, 17, 9, 15, 0)
        # Missed midnight (last auto cycle was yesterday) -> catch-up MUST trigger
        assert needs_today_midnight_catchup(
            now_kst=today_kst,
            state={"last_auto_cycle_date_kst": "2026-12-16"},
        ) is True
        # Never ran before -> catch-up MUST trigger
        assert needs_today_midnight_catchup(
            now_kst=today_kst,
            state={"last_auto_cycle_date_kst": None},
        ) is True
        # Already ran today -> must NOT duplicate
        assert needs_today_midnight_catchup(
            now_kst=today_kst,
            state={"last_auto_cycle_date_kst": "2026-12-17"},
        ) is False

        # Ephemeral container restart (Render Free Tier wipes local JSON state):
        # persistent DB AlertLog from today KST must STILL block duplicate catch-up & Telegram spam!
        from datetime import timezone
        from app.db.models import AlertLog

        db = _make_memory_session()
        db.add(
            AlertLog(
                alert_type="MIDNIGHT_SOURCING",
                severity="INFO",
                title="자정(KST 00:00) 자동 소싱 완료",
                message="test",
                created_at=datetime(2026, 12, 16, 15, 5, 0, tzinfo=timezone.utc),  # 2026-12-17 00:05 KST
            )
        )
        db.commit()
        assert needs_today_midnight_catchup(
            now_kst=today_kst,
            state={"last_auto_cycle_date_kst": None},
            db=db,
        ) is False
        db.close()

    def test_live_item_blocks_when_seller_count_unverified_and_ignores_numeric_id(self, monkeypatch):
        from app.adapters.markets import _extract_core_search_query
        import app.engines.sourcing_engine as se

        # Pure-digit wholesale ID must never override product title
        q = _extract_core_search_query("재물운 해바라기발매트 소프트 규조토", model_code="42270365")
        assert "42270365" not in q
        assert "해바라기발매트" in q

        # When live lookup fails (returns None), live DOME-* item must be rejected (no fake hash pass)
        monkeypatch.setattr(
            se,
            "query_market_price_intel",
            lambda name, model_code="": {
                "query": name,
                "source": "UNAVAILABLE",
                "low_price": None,
                "benchmark_price": None,
                "median_price": None,
                "sample_count": 0,
                "seller_count": None,
            },
        )
        candidate = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DOME-99999999",
            raw_name="미확인 테스트 상품",
            category="생활/디지털",
            supply_price=5000,
            supply_shipping_fee=3000,
            stock_qty=150,
            kc_cert_number="KC-SUPPLY-CERTIFIED",
            market_seller_count=None,
        )
        decision = evaluate_candidate(candidate)
        assert decision.passed is False
        assert any("실시간 검증 실패" in r for r in decision.reject_reasons)

    def test_rejects_overpriced_2_match_item_and_ultra_cheap_item(self, monkeypatch):
        """동일상품이 2곳뿐이어도 무관한 고가 본체로 대체하지 않고 최저가(14,250원) 기준으로 즉시 차단."""
        import app.adapters.markets as m

        def _fake_enuri(q: str, full_product_name: str = "", timeout: int = 8):
            return {
                "ok": True,
                "product_count": 26,
                "seller_count": 2,
                "prices": [14250, 14400],
                "matched_prices": [14250, 14400],
                "all_prices": [14250, 14400, 29300, 32000, 35000],
                "has_exact_prices": True,
            }

        monkeypatch.setattr(m, "_query_enuri_live", _fake_enuri)
        monkeypatch.setattr(
            m,
            "_query_lotteon_live",
            lambda q, full_product_name="", timeout=8: {
                "ok": True,
                "seller_count": 1,
                "matched_prices": [14400],
                "all_prices": [14400],
            },
        )
        monkeypatch.setattr(
            m,
            "_query_11st_live",
            lambda q, full_product_name="", timeout=8: {
                "ok": True,
                "seller_count": 2,
                "matched_prices": [15310],
                "all_prices": [15310],
            },
        )
        intel = m.query_market_price_intel("캔들 워머용 할로겐 유리 조명 전구 램프 3p 35W")
        assert intel["has_exact_prices"] is True
        assert intel["benchmark_price"] == 14250
        assert (
            "ENURI_LIVE" in intel["source"]
            and "LOTTEON_LIVE" in intel["source"]
            and "ELEVENST_LIVE" in intel["source"]
        )

        bulb = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DOME-67964953",
            raw_name="캔들 워머용 할로겐 유리 조명 전구 램프 3p 35W",
            category="생활/디지털",
            supply_price=14400,
            supply_shipping_fee=3000,
            stock_qty=150,
            kc_cert_number="KC-SUPPLY-CERTIFIED",
            market_seller_count=2,
            market_benchmark_price=intel["benchmark_price"],
        )
        bulb_dec = evaluate_candidate(bulb)
        assert bulb_dec.passed is False
        assert any("바가지 공급가 차단" in r for r in bulb_dec.reject_reasons)

        # 초저가 단품(900원 + 배송비 3,000원) + 시중가 미확인도 이중 차단
        monkeypatch.setattr(
            m,
            "_query_enuri_live",
            lambda q, full_product_name="", timeout=8: {
                "ok": True,
                "product_count": 6,
                "seller_count": 2,
                "prices": [],
                "matched_prices": [],
                "all_prices": [],
                "has_exact_prices": False,
            },
        )
        monkeypatch.setattr(
            m,
            "_query_lotteon_live",
            lambda q, full_product_name="", timeout=8: {
                "ok": True,
                "seller_count": 0,
                "matched_prices": [],
                "all_prices": [],
            },
        )
        monkeypatch.setattr(
            m,
            "_query_11st_live",
            lambda q, full_product_name="", timeout=8: {
                "ok": True,
                "seller_count": 0,
                "matched_prices": [],
                "all_prices": [],
            },
        )
        bottle = SupplierCandidate(
            supplier_name="도매매",
            supplier_product_code="DOME-70745057",
            raw_name="롤러볼 향수공병 향수병 디퓨져공병",
            category="생활/디지털",
            supply_price=900,
            supply_shipping_fee=3000,
            stock_qty=150,
            kc_cert_number="KC-SUPPLY-CERTIFIED",
            market_seller_count=2,
            market_benchmark_price=None,
        )
        bottle_dec = evaluate_candidate(bottle)
        assert bottle_dec.passed is False
        assert any("초저가 단품" in r for r in bottle_dec.reject_reasons)
        assert any("시중 소매가 미확인" in r for r in bottle_dec.reject_reasons)

    def test_datalab_keyword_suitability_filter_and_wide_selection(self, monkeypatch):
        """네이버 데이터랩 인기키워드 중 상표권·대형가구·주문제작은 자동 제외하고 빨래건조대·멀티탭·다이어리 등은 통과."""
        import app.adapters.trends as tr
        from app.engines.sourcing_engine import select_criteria_matching_keywords_with_meta

        # Good dropship items pass
        for good in ("빨래건조대", "멀티탭", "다이어리", "보온도시락", "난방텐트", "독서대", "식기건조대", "텀블러"):
            ok, reason = tr.is_dropship_friendly_keyword(good)
            assert ok is True, f"{good} should pass but failed: {reason}"

        # Branded / oversized / custom / footwear items blocked
        for bad in ("스타벅스텀블러", "생활공작소", "안마의자", "노스페이스패딩", "어그부츠", "감사패", "졸업식꽃다발", "냉장고"):
            ok, _reason = tr.is_dropship_friendly_keyword(bad)
            assert ok is False, f"{bad} should be excluded"

        # Mock DataLab category fetch to test multi-category aggregation + wide count
        sample_by_cid = {
            "50000008": ["텀블러", "멀티탭", "빨래건조대", "다이어리", "스타벅스텀블러", "안마의자", "보온도시락", "난방텐트", "독서대", "식기건조대"],
            "50000004": ["행거", "침대", "옷장", "파티션", "극세사이불"],
            "50000003": ["가습기", "냉장고", "온풍기", "무선청소기"],
            "50000007": ["노스페이스패딩", "핫팩", "아이젠", "발열조끼"],
            "50000001": ["어그부츠", "카드지갑", "목도리"],
        }
        tr._DATALAB_CACHE.clear()
        monkeypatch.setattr(
            tr,
            "_fetch_single_category_ranks",
            lambda cat_name, cid, s, e, count=20, timeout=8: {
                "ok": True,
                "category": cat_name,
                "cid": cid,
                "keywords": sample_by_cid.get(cid, []),
            },
        )

        meta = select_criteria_matching_keywords_with_meta(count=15, force_refresh=True)
        assert meta["source"] == "NAVER_DATALAB_LIVE"
        assert len(meta["keywords"]) == 15
        assert "빨래건조대" in meta["keywords"]
        assert "멀티탭" in meta["keywords"]
        assert "다이어리" in meta["keywords"]
        assert "행거" in meta["keywords"]
        assert "가습기" in meta["keywords"]
        assert "스타벅스텀블러" not in meta["keywords"]
        assert "안마의자" not in meta["keywords"]
        assert "노스페이스패딩" not in meta["keywords"]
        assert "어그부츠" not in meta["keywords"]

        # Verify MultiSupplierAdapter implements full BaseSupplierAdapter ABC
        from app.adapters.suppliers import MultiSupplierAdapter

        multi = MultiSupplierAdapter([MockSupplierAdapter()])
        reship = multi.submit_defect_reship_request("DM-2026-001", "PO-1", "파손")
        assert reship.get("status") == "ACCEPTED"

    def test_openrouter_web_price_fallback_when_korean_portals_blocked(self, monkeypatch):
        """해외 클라우드 IP에서 에누리·롯데온·11번가가 모두 차단되면 OpenRouter :online 웹검색으로 시중가 자동 검증."""
        import app.adapters.markets as m
        import app.config as cfg

        monkeypatch.setattr(m, "_query_enuri_live", lambda *a, **kw: {"ok": False})
        monkeypatch.setattr(m, "_query_lotteon_live", lambda *a, **kw: {"ok": False})
        monkeypatch.setattr(m, "_query_11st_live", lambda *a, **kw: {"ok": False})
        monkeypatch.setattr(
            m,
            "_query_openrouter_online_price_intel",
            lambda product_name, query, api_key, timeout=20: {
                "ok": True,
                "low_price": 15900,
                "benchmark_price": 18900,
                "seller_count": 4,
            },
        )
        fake_settings = cfg.Settings(openrouter_api_key="sk-or-v1-test")
        monkeypatch.setattr(m, "get_settings", lambda: fake_settings)

        intel = m.query_market_price_intel("USB 무드등 가습기 충전식 탁상가습기")
        assert intel["source"] == "OPENROUTER_WEB_LIVE"
        assert intel["seller_count"] == 4
        assert intel["benchmark_price"] == 15900

    def test_catalog_excel_import_and_auto_sourcing_adapter(self, monkeypatch):
        """온채널·도매토피아 상품 CSV/엑셀 업로드 후 데이터랩 키워드로 자동 소싱되는지 검증."""
        from app.adapters.catalog_supplier import (
            CatalogSupplierAdapter,
            get_catalog_summary,
            import_supplier_catalog_file,
        )
        import app.adapters.markets as m

        engine = create_engine("sqlite:///:memory:", future=True)
        Base.metadata.create_all(bind=engine)
        Sess = sessionmaker(bind=engine, future=True)
        db = Sess()

        csv_text = (
            "상품코드,상품명,카테고리,공급가,배송비,재고수량,대표이미지\n"
            "10001,스테인리스 접이식 빨래건조대 대형,생활/건강,14500,3000,120,https://example.com/rack.jpg\n"
            "10002,해외직구 미니 텀블러,생활/건강,8000,9000,100,https://example.com/oversea.jpg\n"
        ).encode("utf-8-sig")

        res = import_supplier_catalog_file(db, "도매토피아", "dometopia_sample.csv", csv_text)
        assert res["imported_count"] == 2
        assert res["total_catalog_count"] == 2

        summary = get_catalog_summary(db)
        assert summary[0]["supplier_name"] == "도매토피아"
        assert summary[0]["item_count"] == 2

        monkeypatch.setattr(
            m,
            "query_market_price_intel",
            lambda name, model_code="": {
                "query": name,
                "source": "OPENROUTER_WEB_LIVE",
                "low_price": 25900,
                "benchmark_price": 26900,
                "median_price": 27900,
                "sample_count": 3,
                "seller_count": 4,
                "has_exact_prices": True,
            },
        )
        adapter = CatalogSupplierAdapter(db_session_factory=Sess)
        cands = adapter.fetch_trending_candidates(["빨래건조대"])
        assert len(cands) == 1
        assert cands[0].supplier_name == "도매토피아"
        assert cands[0].supplier_product_code == "DTOP-10001"
        decision = evaluate_candidate(cands[0])
        assert decision.passed is True
        assert decision.expected_margin_rate is not None
        assert decision.expected_margin_rate >= 10.0

        # Also verify Dometopia HTML-table .xls format (banner row 0 + <b> headers row 1 + 공급가<100 fallback)
        dometopia_html = (
            "<html><meta charset='utf-8'><body><table>"
            "<tr><td>* 안내문구</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>"
            "<tr><td><b>상품코드</b></td><td><b>상품명</b></td><td><b>공급가</b></td><td><b>판매가격</b></td>"
            "<td><b>품절여부</b></td><td><b>재고수량</b></td><td><b>배송유형</b></td><td><b>배송비</b></td><td><b>이미지1</b></td></tr>"
            "<tr><td>1386339</td><td>푸드썸 보온도시락 수저 세트</td><td>11</td><td>9500</td><td>0</td><td>95</td><td>3</td><td>2500</td><td>https://dometopia.com/a.jpg</td></tr>"
            "<tr><td>1387399</td><td>품절 테스트 상품</td><td>0</td><td>20000</td><td>1</td><td>0</td><td>3</td><td>2500</td><td>https://dometopia.com/b.jpg</td></tr>"
            "</table></body></html>"
        ).encode("utf-8")
        res_html = import_supplier_catalog_file(db, "도매토피아", "dometopia_goods.xls", dometopia_html)
        assert res_html["imported_count"] == 1
        assert res_html["skipped_count"] == 1
        db.close()
