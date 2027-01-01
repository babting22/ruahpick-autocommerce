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

    def test_openrouter_key_routing_and_image_extraction(self, monkeypatch):
        """OpenRouter 토큰(sk-or-v1-...) 자동 인식 및 텍스트·이미지 응답 파싱 검증."""
        import base64
        from io import BytesIO
        from PIL import Image
        import app.adapters.openrouter as or_mod
        from app.engines.detail_builder_8step import generate_section_photo_with_gemini

        assert or_mod.is_openrouter_key("sk-or-v1-abc123") is True
        assert or_mod.is_openrouter_key("AIzaSyFakeKey") is False

        provider, key = or_mod.resolve_ai_provider_and_key("sk-or-v1-testtoken")
        assert provider == "openrouter"
        assert key == "sk-or-v1-testtoken"

        provider_g, _ = or_mod.resolve_ai_provider_and_key("AIzaSyTestKey")
        assert provider_g == "gemini"

        # Build valid 16x16 PNG data URI returned in OpenRouter message.images format
        buf = BytesIO()
        Image.new("RGB", (16, 16), (220, 200, 180)).save(buf, format="PNG")
        b64_png = base64.b64encode(buf.getvalue()).decode("ascii")
        fake_or_resp = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Generated",
                        "images": [
                            {"image_url": {"url": f"data:image/png;base64,{b64_png}"}}
                        ],
                    }
                }
            ]
        }
        monkeypatch.setattr(or_mod, "_openrouter_post", lambda api_key, payload, timeout=55: fake_or_resp)

        db = _make_memory_session()
        prod = _create_sample_product(db)
        prod.supplier_product_code = "DM-OR-TEST"
        res = generate_section_photo_with_gemini(
            product=prod,
            section_key="hero",
            prompt="따뜻한 미니멀 테이블 위 무드등 실사",
            aspect_ratio="4:3",
            api_key="sk-or-v1-testtoken",
        )
        assert res["model"].startswith("openrouter/")
        assert res["width"] == 860
        assert res["height"] == 645
        assert res["image_url"].startswith("/generated/DM-OR-TEST_sec_hero")

    def test_no_fake_kc_on_neckwarmer_and_humidifier_not_misclassified_as_sensor_lamp(self):
        """넥워머에는 KC 문구·담요 문구가 절대 나오지 않고, 무드등 가습기는 센서등으로 오분류되지 않아야 함."""
        import json
        from app.engines.detail_builder_8step import (
            _detect_product_domain,
            _has_real_kc_cert,
            build_smart_8section_state,
        )

        assert _has_real_kc_cert("KC-SUPPLY-CERTIFIED") is False
        assert _has_real_kc_cert("XU102938-25001A") is True

        db = _make_memory_session()
        nw = Product(
            supplier_name="도매토피아",
            supplier_product_code="DTOP-1371337",
            product_name="안전 반사띠 넥워머 바라클라바(카키)",
            category="겨울용품",
            supply_price=6500,
            supply_shipping_fee=2500,
            hook_option_price=11100,
            main_option_price=19900,
            expected_margin_rate=11.72,
            stock_qty=100,
            kc_cert_number="KC-SUPPLY-CERTIFIED",
        )
        state_nw = build_smart_8section_state(nw)
        dumped_nw = json.dumps(state_nw, ensure_ascii=False)
        assert "KC-SUPPLY-CERTIFIED" not in dumped_nw
        assert "KC 안전" not in dumped_nw
        assert "담요" not in dumped_nw
        assert "방한" in dumped_nw

        assert _detect_product_domain("USB 무드등 가습기 충전식가습기", "생활/디지털") == "electronics"
        hum = Product(
            supplier_name="도매매",
            supplier_product_code="DOME-66177151",
            product_name="USB 무드등 가습기 충전식가습기 탁상가습기",
            category="생활/디지털",
            supply_price=12580,
            supply_shipping_fee=3000,
            hook_option_price=18800,
            main_option_price=36100,
            expected_margin_rate=29.87,
            stock_qty=150,
            kc_cert_number="KC-SUPPLY-CERTIFIED",
        )
        state_hum = build_smart_8section_state(hum)
        dumped_hum = json.dumps(state_hum, ensure_ascii=False)
        assert "움직임을 감지" not in dumped_hum
        assert "벽에 못을 박지" not in dumped_hum
        assert "KC-SUPPLY-CERTIFIED" not in dumped_hum
        db.close()

    def test_naver_thumbnail_full_bleed_square_and_duplicate_guard(self, monkeypatch):
        """레터박스 흰 여백이 있는 썸네일이 정확히 1000x1000 꽉 찬 정사각형으로 변환되고 중복 등록을 차단하는지 검증."""
        from PIL import Image
        from app.adapters.naver_commerce import NaverCommerceClient, _prepare_naver_image_bytes

        # 1) Create a 1000x1000 image with 180px white letterbox bars top & bottom (dark subject inside)
        canvas = Image.new("RGB", (1000, 1000), (255, 255, 255))
        subject = Image.new("RGB", (1000, 640), (60, 80, 110))
        canvas.paste(subject, (0, 180))
        buf = BytesIO()
        canvas.save(buf, format="JPEG", quality=95)

        out_bytes, mime = _prepare_naver_image_bytes(buf.getvalue(), ensure_square_min=1000)
        assert mime == "image/jpeg"
        out_img = Image.open(BytesIO(out_bytes))
        assert out_img.size == (1000, 1000)
        # Top and bottom edges must now be full-bleed subject color, NOT white letterbox bars
        top_px = out_img.getpixel((500, 10))
        bot_px = out_img.getpixel((500, 990))
        assert top_px[0] < 120 and bot_px[0] < 120

        # 2) Duplicate-registration guard matches sellerManagementCode or normalized title
        client = NaverCommerceClient(client_id="dummy", client_secret="$2a$10$dummy")
        fake_search = {
            "contents": [
                {
                    "originProductNo": 13911172747,
                    "channelProducts": [
                        {
                            "sellerManagementCode": "DOME-66177151",
                            "modelName": "DOME-66177151",
                            "name": "USB 무드등 가습기 충전식가습기 탁상가습기 데스크가습기",
                        }
                    ],
                }
            ]
        }
        monkeypatch.setattr(client, "_request_json", lambda method, path, payload=None, timeout=20: fake_search)
        assert client.find_existing_origin_product_no("DOME-66177151", "아무 제목") == 13911172747
        assert client.find_existing_origin_product_no("OTHER-999", "USB 무드등 가습기 충전식가습기 탁상가습기 데스크가습기") == 13911172747
        assert client.find_existing_origin_product_no("OTHER-999", "완전히 새로운 무선 청소기") is None

    def test_openrouter_video_402_falls_back_to_lower_cost_model_with_silent_audio(self, monkeypatch):
        """고가 모델(Veo)이 잔액 부족(HTTP 402)을 반환해도 저비용 720p 모델로 자동 폴백하고 generate_audio=False를 전달해야 함."""
        from app.adapters import openrouter as or_mod

        called_payloads: list[dict] = []

        def fake_request_json(url, api_key, payload=None, method="GET", timeout=45):
            if method == "POST":
                called_payloads.append(dict(payload or {}))
                if payload and payload.get("model") == "google/veo-3.1-lite":
                    raise RuntimeError("HTTP 402: Insufficient credits for veo-3.1-lite reserve")
                return {
                    "id": "vid_test_123",
                    "status": "completed",
                    "urls": ["https://example.invalid/test.mp4"],
                }
            return {"id": "vid_test_123", "status": "completed", "urls": ["https://example.invalid/test.mp4"]}

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"FAKE_MP4_DATA" * 600

        monkeypatch.setattr(or_mod, "_openrouter_request_json", fake_request_json)
        monkeypatch.setattr(or_mod.urllib.request, "urlopen", lambda req, timeout=90: _FakeResp())

        video_bytes, engine, meta = or_mod.openrouter_generate_video(
            api_key="sk-or-v1-test",
            prompt="Calm Korean living room with warm mood light",
            aspect_ratio="9:16",
            duration=8,
        )
        assert len(video_bytes) > 5000
        assert engine == "openrouter/x-ai/grok-imagine-video-1.5-lite"
        assert len(called_payloads) == 2
        assert called_payloads[0]["model"] == "google/veo-3.1-lite"
        assert called_payloads[0]["generate_audio"] is False
        assert called_payloads[1]["model"] == "x-ai/grok-imagine-video-1.5-lite"
        assert called_payloads[1]["generate_audio"] is False
        assert meta["resolution"] == "720p"

    def test_raw_clips_vault_persists_and_free_remaster_uses_zero_ai_calls(self, monkeypatch, tmp_path):
        """후반 마스터링이 실패해도 결제된 원본 클립이 RAW_CLIPS_DIR에 안전 보관되고, 무료 재합성은 AI 호출 0회로 복구되어야 함."""
        from app.engines import shortform_generator as sg

        monkeypatch.setattr(sg, "GENERATED_DIR", tmp_path)
        raw_dir = tmp_path / "raw_clips"
        raw_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(sg, "RAW_CLIPS_DIR", raw_dir)

        db = _make_memory_session()
        prod = _create_sample_product(db)
        prod.supplier_product_code = "VAULT-TEST-01"

        # Simulate archived paid raw clips on disk
        act1 = raw_dir / "VAULT-TEST-01_act1_raw.mp4"
        act2 = raw_dir / "VAULT-TEST-01_act2_raw.mp4"
        act1.write_bytes(b"RAW_ACT1_MP4" * 800)
        act2.write_bytes(b"RAW_ACT2_MP4" * 800)

        paths, urls = sg.get_saved_raw_clips(prod, ts=12345)
        assert len(paths) == 2
        assert urls == [
            "/generated/raw_clips/VAULT-TEST-01_act1_raw.mp4?v=12345",
            "/generated/raw_clips/VAULT-TEST-01_act2_raw.mp4?v=12345",
        ]

        # Ensure remaster NEVER touches OpenRouter video/image APIs
        def _forbid_ai(*args, **kwargs):
            raise AssertionError("무료 재합성 중 외부 AI API를 호출하면 안 됩니다!")

        monkeypatch.setattr(sg, "openrouter_generate_video", _forbid_ai)
        monkeypatch.setattr(sg, "openrouter_generate_image", _forbid_ai)

        def _fake_master(clip_paths, out_mp4_path, **kwargs):
            assert len(clip_paths) == 2
            out_mp4_path.write_bytes(b"MASTERED_MP4" * 800)
            return out_mp4_path, 16.2

        def _fake_gif(mastered_mp4_path, gif_path, target_width=420):
            gif_path.write_bytes(b"GIF89a" + b"0" * 2000)
            return 420, 746

        monkeypatch.setattr(sg, "master_drama_film", _fake_master)
        monkeypatch.setattr(sg, "_extract_mastered_video_to_smartstore_gif", _fake_gif)

        res = sg.remaster_drama_shortform_from_saved_clips(
            product=prod,
            existing_state={"top_shortform": {"drama_title": "테스트 드라마"}},
        )
        assert res.has_saved_raw_clips is True
        assert len(res.raw_clip_urls) == 2
        assert "$0" in res.engine
        assert res.duration_seconds == 16
        db.close()

    def test_video_prompt_never_leaks_wall_lamp_into_diary_or_humidifier(self):
        """다이어리 속지나 2L 가습기 영상 프롬프트에 벽면 센서 무드등·침실 불 끄기 문구가 절대 섞이지 않아야 함."""
        from app.engines import shortform_generator as sg

        db = _make_memory_session()
        diary = Product(
            supplier_name="도매토피아",
            supplier_product_code="DTOP-1381921",
            product_name="스토리 6공 도트 다이어리 속지 135매(A6)",
            category="문구/오피스",
            supply_price=2400,
            supply_shipping_fee=2500,
            hook_option_price=8000,
            main_option_price=14500,
            expected_margin_rate=27.9,
            stock_qty=100,
        )
        humidifier = Product(
            supplier_name="도매매",
            supplier_product_code="DOME-61565778",
            product_name="미니 대용량 3구 가습기 USB 거실 침실 무드등 2L",
            category="계절가전",
            supply_price=18000,
            supply_shipping_fee=3000,
            hook_option_price=33100,
            main_option_price=63200,
            expected_margin_rate=24.0,
            stock_qty=100,
        )
        lamp = Product(
            supplier_name="도매매",
            supplier_product_code="DOME-64983038",
            product_name="인체감응 무드등 주황 센서야간등 충전식센서등",
            category="인테리어조명",
            supply_price=4800,
            supply_shipping_fee=2500,
            hook_option_price=11300,
            main_option_price=21100,
            expected_margin_rate=25.0,
            stock_qty=150,
        )

        assert sg._is_wall_sensor_lamp(diary.product_name) is False
        assert sg._is_humidifier_item(diary.product_name) is False
        assert sg._is_wall_sensor_lamp(humidifier.product_name) is False
        assert sg._is_humidifier_item(humidifier.product_name) is True
        assert sg._is_wall_sensor_lamp(lamp.product_name) is True

        sc_diary = {"scenes": [{"act": 1, "time_range": "0~4초", "visual_prompt_en": "Writing neatly in an A6 dot grid notebook at a sunlit cafe desk"}]}
        p_d1 = sg._build_act_video_prompt(diary, sc_diary, act_num=1)
        p_d2 = sg._build_act_video_prompt(diary, sc_diary, act_num=2)
        for p in (p_d1, p_d2):
            assert "wireless wall light" not in p
            assert "motion-sensor light" not in p
            assert "taps it cleanly OFF" not in p
            assert "white duvet" not in p

        sc_hum = {"scenes": [{"act": 1, "time_range": "0~4초", "visual_prompt_en": "Soft mist rising from a 2L desktop humidifier"}]}
        p_h1 = sg._build_act_video_prompt(humidifier, sc_hum, act_num=1)
        p_h2 = sg._build_act_video_prompt(humidifier, sc_hum, act_num=2)
        assert "tabletop humidifier" in p_h1 and "fine silky cool mist" in p_h1
        assert "wireless wall light" not in p_h1 and "motion-sensor light" not in p_h2

        sc_lamp = {"scenes": [{"act": 1, "time_range": "0~4초", "visual_prompt_en": "Warm sensor night light on wall"}]}
        p_l1 = sg._build_act_video_prompt(lamp, sc_lamp, act_num=1)
        assert "wireless wall light" in p_l1 and "360-degree warm golden halo" in p_l1
        db.close()

    def test_diary_physical_mechanics_vision_qa_and_distinct_per_product_bgm(self, monkeypatch, tmp_path):
        """6공 다이어리 속지 물리 규칙·비전 QA 재촬영·상품별 차별화된 BGM 파형을 검증."""
        from app.engines import shortform_generator as sg
        from app.engines.shortform_audio import generate_cinematic_bgm_wav

        # 1) 6-ring diary mechanics strictly forbid peeling from center spine
        rules = sg._get_product_physical_mechanics_rules("스토리 6공 도트 다이어리 속지 135매(A6)")
        assert "6-RING BINDER" in rules
        assert "NEVER peel" in rules

        # 2) Auto BGM mood assigns distinct genres per product category
        assert sg._pick_auto_bgm_mood("스토리 6공 도트 다이어리 속지 135매(A6)", "warm_drama") == "cozy_lofi"
        assert sg._pick_auto_bgm_mood("미니 대용량 3구 가습기 USB 거실 침실 무드등 2L", "warm_drama") == "serene_mist"
        assert sg._pick_auto_bgm_mood("속옷 양말 집게형 건조대 원형 옷걸이 행거", "warm_drama") == "bright_daily"
        assert sg._pick_auto_bgm_mood("인체감응 무드등 주황 센서야간등", "warm_drama") == "warm_drama"

        # 3) Generated BGM WAVs for two different products must be acoustically distinct
        wav1 = generate_cinematic_bgm_wav(tmp_path / "bgm_diary.wav", duration_seconds=3.0, mood="cozy_lofi", seed_key="스토리 6공 도트 다이어리 속지")
        wav2 = generate_cinematic_bgm_wav(tmp_path / "bgm_lamp.wav", duration_seconds=3.0, mood="warm_drama", seed_key="인체감응 무드등 주황 센서야간등")
        assert wav1.read_bytes() != wav2.read_bytes()

        # 4) Vision QA automatically rejects a physically broken keyframe (<84) and triggers 1 fix regeneration
        gen_calls: list[str] = []
        from PIL import Image
        buf = BytesIO()
        Image.new("RGB", (360, 640), (220, 210, 195)).save(buf, format="JPEG")
        fake_jpg = buf.getvalue()

        def _fake_gen_img(api_key, prompt, aspect_ratio="9:16", ref_image_data_uri=None, timeout=65):
            gen_calls.append(prompt)
            return fake_jpg, "image/jpeg", "openrouter/test-img"

        qa_verdicts = iter([
            (False, 52, "Stop peeling page upward from center spine; keep pages flat on 6 metal rings"),
            (True, 92, ""),
        ])
        monkeypatch.setattr(sg, "openrouter_generate_image", _fake_gen_img)
        monkeypatch.setattr(sg, "_inspect_keyframe_with_vision_qa", lambda p, uri, k: next(qa_verdicts))

        db = _make_memory_session()
        diary = Product(
            supplier_name="도매토피아",
            supplier_product_code="DTOP-1381921",
            product_name="스토리 6공 도트 다이어리 속지 135매(A6)",
            category="문구/오피스",
            supply_price=2400,
            supply_shipping_fee=2500,
            hook_option_price=8000,
            main_option_price=14500,
            expected_margin_rate=27.9,
            stock_qty=100,
        )
        uri, url, log = sg._compose_product_anchored_drama_first_frame(
            product=diary,
            scenario={"scenes": [{"visual_prompt_en": "Writing neatly in A6 6-ring diary"}]},
            ref_image_bytes=fake_jpg,
            ref_mime="image/jpeg",
            or_key="sk-or-v1-test",
            aspect_ratio="9:16",
            out_path=tmp_path / "diary_ff.jpg",
        )
        assert uri and url
        assert len(gen_calls) == 2
        assert "CRITICAL FIX FROM PHYSICAL QA INSPECTOR" in gen_calls[1]
        assert "92점" in log["note"]
        db.close()

    def test_ai_driven_cut_plan_respects_dynamic_2_or_3_cuts_without_hardcoded_template(self):
        """고정 템플릿 대신 Agent 1/2가 상품 활용성에 따라 설계한 cuts(2컷 또는 3컷)를 그대로 실행하되 물리 규칙을 주입해야 함."""
        from app.engines import shortform_generator as sg

        hum = Product(
            supplier_name="도매매",
            supplier_product_code="DOME-61565778",
            product_name="미니 대용량 3구 가습기 USB 거실 침실 무드등 2L",
            category="계절가전",
            supply_price=18000,
            supply_shipping_fee=3000,
            hook_option_price=33100,
            main_option_price=64700,
            expected_margin_rate=24.0,
            stock_qty=100,
        )
        # When scenario has no cuts array -> returns None (no forced hardcoded template!)
        assert sg._build_multi_space_cut_plan(hum, {"scenario_summary": "기본"}) is None

        # When AI plans 3 utility-driven cuts -> preserves all 3 cuts with physical mechanics guardrails
        ai_scenario = {
            "cuts": [
                {"cut_no": 1, "label": "사무실 책상", "duration": 4, "new_keyframe": True, "keyframe_prompt_en": "Office desk laptop mist", "video_prompt_en": "Mist rises at desk"},
                {"cut_no": 2, "label": "거실 테이블", "duration": 4, "new_keyframe": True, "keyframe_prompt_en": "Living room coffee table mist", "video_prompt_en": "Abundant 2L mist"},
                {"cut_no": 3, "label": "밤 침실 협탁", "duration": 6, "new_keyframe": True, "keyframe_prompt_en": "Cozy bedroom nightstand glow", "video_prompt_en": "Soft sleep glow"},
            ]
        }
        plan = sg._build_multi_space_cut_plan(hum, ai_scenario)
        assert plan is not None
        assert len(plan) == 3
        assert [c["duration"] for c in plan] == [4, 4, 6]
        assert all("TABLETOP HUMIDIFIER" in c["keyframe_prompt"] for c in plan)
        assert plan[0]["new_keyframe"] is True and plan[1]["new_keyframe"] is True
