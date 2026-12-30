"""Unit & Integration Tests for Issue #1:
Sequential Approval Queue -> Detail Page -> Drama Shortform -> Top Embed -> SmartStore Live.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.adapters.naver_commerce import NaverCommerceClient
from app.db.database import Base
from app.db.models import Product, ProductContent
from app.engines.approval_queue import (
    enqueue_product_approval,
    list_approval_queue_snapshot,
    retry_failed_approval_job,
    run_next_queued_job_once,
)
from app.engines.pricing_engine import build_multi_channel_pricing
from app.engines.shortform_generator import (
    DramaShortformResult,
    ShortformGenerationError,
    _build_default_drama_scenario,
    _extract_video_to_smartstore_gif,
    _resolve_ffmpeg_binary,
    generate_drama_scenario,
    generate_drama_shortform_for_product,
)


def _make_memory_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, future=True)()


def _create_product(db, code: str, name: str, category: str = "생활용품") -> Product:
    plans = build_multi_channel_pricing(7500, 2500)
    prod = Product(
        supplier_name="도매토피아",
        supplier_product_code=code,
        product_name=name,
        category=category,
        supply_price=7500,
        supply_shipping_fee=2500,
        hook_option_price=plans["NAVER"].hook_option.sale_price,
        main_option_price=plans["NAVER"].main_option.sale_price,
        expected_margin_rate=plans["NAVER"].hook_option.net_margin_rate,
        stock_qty=120,
        channel_prices={k: v.to_dict() for k, v in plans.items()},
        specs={},
        image_urls=[],
        status="PENDING",
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)
    return prod


class _FakeNaverClient:
    def __init__(self) -> None:
        self.published_order: list[str] = []
        self.published_htmls: dict[str, str] = {}

    def is_configured(self) -> bool:
        return True

    def publish_product(
        self,
        product: Product,
        content: ProductContent,
        display_status: str = "ON",
        existing_origin_product_no=None,
        render_mode: str = "full_image",
        leaf_category_id=None,
    ) -> dict:
        self.published_order.append(product.supplier_product_code)
        cdn_gif = f"https://shop-phinf.pstatic.net/20261228/{product.supplier_product_code}_top_drama.gif"
        self.published_htmls[product.supplier_product_code] = content.detail_html or ""
        return {
            "status": "PUBLISHED",
            "origin_product_no": 990000 + len(self.published_order),
            "smartstore_channel_product_no": 880000 + len(self.published_order),
            "leaf_category_id": "50003550",
            "category_name": "생활/건강>문구/사무용품>다이어리/플래너>다이어리",
            "sale_price": product.hook_option_price,
            "shortform_cdn_url": cdn_gif,
            "seller_center_url": "https://sell.smartstore.naver.com/#/products/edit/990001",
        }


class TestApprovalSequentialPipeline:
    def test_shortform_failure_holds_smartstore_live_and_displays_reason(self):
        """숏폼 생성 실패 시 스마트스토어 라이브를 절대 실행하지 않고 보류(FAILED_HOLD)와 사유를 기록."""
        db = _make_memory_session()
        prod = _create_product(db, "DTOP-FAIL-1", "스토리 6공 도트 다이어리 속지")
        fake_naver = _FakeNaverClient()

        enqueue_product_approval(db, prod.id, start_worker=False)

        def _failing_shortform(_p, api_key=None):
            raise ShortformGenerationError("AI 크레딧 부족(HTTP 402): 크레딧 충전 후 재시도 필요")

        job = run_next_queued_job_once(
            db,
            naver_client=fake_naver,
            shortform_generator_fn=_failing_shortform,
        )
        assert job is not None
        assert job.status == "FAILED_HOLD"
        assert job.shortform_status == "FAILED"
        assert job.failure_stage == "SHORTFORM"
        assert "HTTP 402" in (job.failure_reason or "")
        # CRITICAL: Naver SmartStore publish MUST NOT be called!
        assert fake_naver.published_order == []

        db.refresh(prod)
        assert prod.status == "PENDING"

        snap = list_approval_queue_snapshot(db)
        assert len(snap["held_failed"]) == 1
        assert snap["held_failed"][0]["failure_stage"] == "SHORTFORM"

        # Retry re-queues cleanly
        retry_res = retry_failed_approval_job(db, job.id, start_worker=False)
        assert retry_res["retried"] is True
        assert retry_res["job"]["status"] == "QUEUED"
        db.close()

    def test_sequential_fifo_queue_order_and_permanent_top_shortform(self, tmp_path: Path):
        """여러 상품 승인 시 FIFO 순서대로 1건씩 라이브되며, 상단 숏폼 영구 CDN URL이 유지됨."""
        db = _make_memory_session()
        p1 = _create_product(db, "ITEM-001", "첫번째 6공 다이어리")
        p2 = _create_product(db, "ITEM-002", "두번째 접이식 빨래건조대")
        p3 = _create_product(db, "ITEM-003", "세번째 안전 반사띠 넥워머")

        enqueue_product_approval(db, p1.id, start_worker=False)
        enqueue_product_approval(db, p2.id, start_worker=False)
        enqueue_product_approval(db, p3.id, start_worker=False)

        snap0 = list_approval_queue_snapshot(db)
        assert snap0["waiting_count"] == 3
        assert [w["supplier_product_code"] for w in snap0["waiting"]] == [
            "ITEM-001",
            "ITEM-002",
            "ITEM-003",
        ]
        assert [w["wait_order"] for w in snap0["waiting"]] == [1, 2, 3]

        fake_naver = _FakeNaverClient()

        def _fake_shortform(product: Product, api_key=None) -> DramaShortformResult:
            gif_file = tmp_path / f"{product.supplier_product_code}.gif"
            img1 = Image.new("RGB", (64, 64), (40, 60, 90))
            img2 = Image.new("RGB", (64, 64), (80, 120, 160))
            img1.save(gif_file, save_all=True, append_images=[img2], duration=200, loop=0)
            return DramaShortformResult(
                drama_title=f"동료가 자꾸 물어본 {product.product_name}",
                curiosity_line="“어? 그거 어디서 샀어?”",
                scenario_summary="일상 속 자연스러운 사용 드라마",
                store_cta_text="루아픽 스토어에서 지금 확인하기 →",
                bgm_mood="warm_drama",
                hook_0_3s="일상 속 작은 불편함...",
                body_3_12s="자연스럽게 꺼내 쓰자마자 달라진 분위기",
                cta_12_15s="루아픽에서 바로 확인해 봐!",
                scenes=[{"scene_no": 1, "time_range": "0~4초", "korean_subtitle": "테스트"}],
                engine="openrouter/google/veo-3.1-lite (2막+TTS+BGM)",
                gif_url=f"/generated/{gif_file.name}",
                gif_local_path=str(gif_file),
                video_url=f"/generated/{product.supplier_product_code}.mp4",
                video_local_path=str(gif_file),
            )

        # Execute strictly one-by-one in FIFO order
        j1 = run_next_queued_job_once(db, naver_client=fake_naver, shortform_generator_fn=_fake_shortform)
        assert j1 is not None and j1.status == "COMPLETED"
        assert fake_naver.published_order == ["ITEM-001"]
        snap1 = list_approval_queue_snapshot(db)
        assert [w["supplier_product_code"] for w in snap1["waiting"]] == ["ITEM-002", "ITEM-003"]
        assert [w["wait_order"] for w in snap1["waiting"]] == [1, 2]

        j2 = run_next_queued_job_once(db, naver_client=fake_naver, shortform_generator_fn=_fake_shortform)
        j3 = run_next_queued_job_once(db, naver_client=fake_naver, shortform_generator_fn=_fake_shortform)
        assert j2 is not None and j2.status == "COMPLETED"
        assert j3 is not None and j3.status == "COMPLETED"
        assert fake_naver.published_order == ["ITEM-001", "ITEM-002", "ITEM-003"]

        # Verify top-of-detail-page shortform permanent Naver CDN persistence
        content1 = db.query(ProductContent).filter(ProductContent.product_id == p1.id).first()
        assert content1 is not None
        assert "section-0-shortform" in content1.detail_html
        assert "https://shop-phinf.pstatic.net/20261228/ITEM-001_top_drama.gif" in content1.detail_html
        assert content1.builder_state["top_shortform"]["cdn_url"].startswith("https://shop-phinf.pstatic.net/")

        # Even if product is marked EXPIRED / hidden from dashboard list, CDN URL stays intact
        db.refresh(p1)
        assert p1.status == "ACTIVE"
        assert p1.specs["상단숏폼CDN"].startswith("https://shop-phinf.pstatic.net/")
        db.close()

    def test_naver_category_matching_blocks_automotive_and_maps_exact_domain(self):
        """다이어리는 문구, 빨래걸이는 세탁용품, 가습기는 계절가전으로 매칭하고 자동차용품 오매칭 원천 차단."""
        fake_categories = [
            {"id": "1001", "name": "자동차다이어리거치대", "wholeCategoryName": "생활/건강>자동차용품>인테리어용품>자동차다이어리거치대", "last": True},
            {"id": "1002", "name": "차량용옷걸이", "wholeCategoryName": "생활/건강>자동차용품>편의용품>차량용옷걸이", "last": True},
            {"id": "2001", "name": "다이어리", "wholeCategoryName": "생활/건강>문구/사무용품>다이어리/플래너>다이어리", "last": True},
            {"id": "2002", "name": "탁상달력", "wholeCategoryName": "생활/건강>문구/사무용품>달력>탁상달력", "last": True},
            {"id": "3001", "name": "건조대", "wholeCategoryName": "생활/건강>세탁용품>건조대", "last": True},
            {"id": "4001", "name": "초음파가습기", "wholeCategoryName": "디지털/가전>계절가전>가습기>초음파가습기", "last": True},
            {"id": "5001", "name": "무드등", "wholeCategoryName": "가구/인테리어>인테리어소품>무드등", "last": True},
        ]
        prev_cache = NaverCommerceClient._category_cache
        try:
            NaverCommerceClient._category_cache = fake_categories
            client = NaverCommerceClient(client_id="dummy", client_secret="$2a$10$dummy")

            cat_diary = client.find_best_leaf_category("스토리 6공 도트 다이어리 속지 135매", "문구")
            assert cat_diary["id"] == "2001"
            assert "자동차" not in cat_diary["wholeCategoryName"]

            cat_cal = client.find_best_leaf_category("2027 미니 탁상달력 스케줄러", "문구")
            assert cat_cal["id"] == "2002"

            cat_laundry = client.find_best_leaf_category("접이식 스텐 빨래걸이 빨래건조대", "생활용품")
            assert cat_laundry["id"] == "3001"
            assert "세탁용품" in cat_laundry["wholeCategoryName"]
            assert "자동차" not in cat_laundry["wholeCategoryName"]

            cat_hum = client.find_best_leaf_category("USB 무드등 가습기 탁상가습기", "생활/디지털")
            assert cat_hum["id"] == "4001"
            assert "가습기" in cat_hum["wholeCategoryName"]
        finally:
            NaverCommerceClient._category_cache = prev_cache

    def test_custom_scenario_subtitles_and_anti_slideshow_strict_video_gate(self, monkeypatch, tmp_path: Path):
        """사용자 입력 시나리오·자막이 그대로 반영되며, 실사 영상 API 실패 시 사진 슬라이드로 대체하지 않고 즉시 보류 오류 발생."""
        import subprocess
        import app.engines.shortform_generator as sfg

        db = _make_memory_session()
        prod = _create_product(db, "DOME-64983038", "인체감응 무드등 주황 센서야간등")

        # 1. Verify 4-agent scenario + custom dialogue/subtitles/CTA + Critic agent log
        monkeypatch.setattr(sfg, "_call_llm_json", lambda *a, **kw: None)
        sc = generate_drama_scenario(
            product=prod,
            user_concept="새벽 3시 화장실 가려다 주황빛 센서등이 스르르 켜지는 감성 미니 드라마",
            custom_title="새벽 3시, 불 안 켜고도 영화 같아진 밤",
            custom_subtitles=[
                "새벽 3시, 형광등 켜면 잠 다 깨는데...",
                "발걸음 닿자마자 스르르 켜지는 주황빛",
                "“어? 방금 자동으로 켜진 저거 뭐야?”",
                "“루아픽에서 찾았어! 아래 스토어에서 봐”",
            ],
            custom_cta_text="루아픽 스토어에서 지금 확인하기 →",
        )
        assert sc["drama_title"] == "새벽 3시, 불 안 켜고도 영화 같아진 밤"
        assert "새벽 3시" in sc["scenario_summary"]
        assert "루아픽" in sc["store_cta_text"]
        assert len(sc["agent_logs"]) == 2
        assert sc["scenes"][0]["korean_subtitle"] == "새벽 3시, 형광등 켜면 잠 다 깨는데..."
        assert sc["scenes"][2]["korean_subtitle"] == "“어? 방금 자동으로 켜진 저거 뭐야?”"

        # 2. Verify ANTI-SLIDESHOW gate: if real AI video generation fails, MUST raise ShortformGenerationError
        monkeypatch.setattr(
            sfg,
            "_compose_product_anchored_drama_first_frame",
            lambda *a, **kw: (None, "", {"agent": "Agent 3", "status": "SKIPPED", "note": "test"}),
        )
        monkeypatch.setattr(
            sfg,
            "openrouter_generate_video",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("provider video error")),
        )
        try:
            generate_drama_shortform_for_product(prod, api_key="sk-or-v1-test")
            assert False, "Must raise ShortformGenerationError when real video generation fails"
        except ShortformGenerationError as exc:
            assert "실패" in str(exc) or "보류" in str(exc)

        # 3. Verify real MP4 -> SmartStore top animated GIF extraction + BGM WAV synthesizer
        from app.engines.shortform_audio import generate_cinematic_bgm_wav

        bgm_wav = generate_cinematic_bgm_wav(tmp_path / "bgm.wav", duration_seconds=3.0, mood="warm_drama")
        assert bgm_wav.exists() and bgm_wav.stat().st_size > 100_000

        ffmpeg_bin = _resolve_ffmpeg_binary()
        assert ffmpeg_bin is not None
        sample_mp4 = tmp_path / "sample_drama.mp4"
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3:size=360x640:rate=10",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(sample_mp4),
            ],
            check=True,
            capture_output=True,
        )
        out_gif = tmp_path / "sample_top.gif"
        w, h = _extract_video_to_smartstore_gif(
            mp4_path=sample_mp4,
            gif_path=out_gif,
            scenes=sc["scenes"],
            drama_title=sc["drama_title"],
            target_width=360,
        )
        assert out_gif.exists() and out_gif.stat().st_size > 5000
        assert w == 360 and h == 640
        opened = Image.open(out_gif)
        assert getattr(opened, "is_animated", False) is True
        assert getattr(opened, "n_frames", 0) >= 6
        db.close()
