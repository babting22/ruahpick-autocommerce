"""Content Generation (8-Section Detail Builder, 15s Shortform) & Excel Export API Router."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Product, ProductContent
from app.engines.content_generator import (
    export_products_to_excel,
    generate_and_save_content,
)
from app.engines.detail_builder_8step import (
    ASPECT_SPECS,
    SECTION_META,
    build_smart_8section_state,
    compose_product_cutout_studio,
    generate_section_photo_with_gemini,
    render_8section_detail_html,
)

router = APIRouter(prefix="/api/contents", tags=["contents"])


class GenerateContentRequest(BaseModel):
    dispatch_webhook: bool = False
    tone: Literal["brand", "premium", "deal"] = "brand"
    api_key: str | None = None


class SaveBuilderStateRequest(BaseModel):
    builder_state: dict[str, Any]


class GenerateSectionImageRequest(BaseModel):
    section_key: str
    prompt: str | None = None
    aspect_ratio: str = "4:3"
    api_key: str | None = None


class ComposeCutoutRequest(BaseModel):
    section_key: str = "process"
    aspect_ratio: str = "4:3"
    source_image_url: str | None = None


class PublishNaverRequest(BaseModel):
    leaf_category_id: str | None = None
    display_status: Literal["ON", "WAIT"] = "ON"
    force_new: bool = False


class PlanDramaShortformRequest(BaseModel):
    user_concept: str | None = None
    drama_title: str | None = None
    subtitles: list[str] | None = None
    dialogues: list[str] | None = None
    store_cta_text: str | None = None
    bgm_mood: Literal["warm_drama", "cozy_lofi", "bright_daily"] | None = None
    api_key: str | None = None


class GenerateDramaShortformRequest(BaseModel):
    drama_title: str | None = None
    scenario_text: str | None = None
    subtitles: list[str] | None = None
    dialogues: list[str] | None = None
    store_cta_text: str | None = None
    bgm_mood: Literal["warm_drama", "cozy_lofi", "bright_daily"] = "warm_drama"
    duration_seconds: int = 18
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    include_dialogue: bool = False
    include_subtitles: bool = False
    api_key: str | None = None


class RemasterDramaShortformRequest(BaseModel):
    drama_title: str | None = None
    store_cta_text: str | None = None
    bgm_mood: Literal["warm_drama", "cozy_lofi", "bright_daily"] = "warm_drama"
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"


@router.get("/shortform/review-list")
def list_shortform_review_items(db: Session = Depends(get_db)) -> dict:
    """Return all Auto-Commerce products with generated shortform videos or archived raw clips
    so users can inspect, preview, remaster, and publish directly inside Auto-Commerce."""
    from app.engines.shortform_generator import get_saved_raw_clips

    products = db.query(Product).order_by(Product.created_at.desc()).all()
    items: list[dict[str, Any]] = []
    for p in products:
        c = db.query(ProductContent).filter(ProductContent.product_id == p.id).first()
        st = (c.builder_state or {}) if (c and isinstance(c.builder_state, dict)) else {}
        tsf = dict(st.get("top_shortform") or {})
        _, raw_urls = get_saved_raw_clips(p)
        video_url = str(tsf.get("video_url") or "")
        gif_url = str(tsf.get("gif_url") or "")
        cdn_url = str(tsf.get("cdn_url") or (p.specs or {}).get("상단숏폼CDN") or "")
        status = str(tsf.get("status") or ("COMPLETED" if (video_url or cdn_url or gif_url) else ""))
        if not (video_url or gif_url or cdn_url or raw_urls or status in ("GENERATING", "FAILED")):
            continue
        items.append(
            {
                "product_id": p.id,
                "product_name": p.product_name,
                "supplier_product_code": p.supplier_product_code,
                "status": status or "PENDING",
                "failure_reason": tsf.get("failure_reason"),
                "drama_title": tsf.get("drama_title") or p.product_name,
                "curiosity_line": tsf.get("curiosity_line") or "",
                "scenario_summary": tsf.get("scenario_summary") or "",
                "store_cta_text": tsf.get("store_cta_text") or "루아픽 스토어에서 지금 확인하기 →",
                "bgm_mood": tsf.get("bgm_mood") or "warm_drama",
                "video_url": video_url,
                "video_local_path": tsf.get("video_local_path") or "",
                "gif_url": gif_url,
                "cdn_url": cdn_url,
                "first_frame_url": tsf.get("first_frame_url") or "",
                "engine": tsf.get("engine") or "",
                "duration_seconds": tsf.get("duration_seconds") or 0,
                "has_saved_raw_clips": bool(raw_urls),
                "raw_clip_urls": raw_urls,
                "smartstore_registered": bool(
                    (p.specs or {}).get("스마트스토어상품번호")
                    or (p.specs or {}).get("스마트스토어원상품번호")
                ),
            }
        )
    return {"items": items, "count": len(items)}


def _ensure_content_and_state(db: Session, product_id: str) -> tuple[Product, ProductContent, dict[str, Any]]:
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    content = db.query(ProductContent).filter(ProductContent.product_id == product_id).first()
    if not content:
        raise HTTPException(status_code=404, detail="Generated content not found")
    state = content.builder_state
    if not isinstance(state, dict) or not state.get("sections"):
        state = build_smart_8section_state(product)
        content.builder_state = state
        db.commit()
        db.refresh(content)
    return product, content, state


@router.get("/{product_id}")
def get_product_content(product_id: str, db: Session = Depends(get_db)) -> dict:
    product, content, state = _ensure_content_and_state(db, product_id)
    return {
        "product_id": content.product_id,
        "seo_title": content.seo_title,
        "detail_html": content.detail_html,
        "builder_state": state,
        "section_meta": SECTION_META,
        "aspect_specs": ASPECT_SPECS,
        "shortform_script": content.shortform_script,
        "card_news": content.card_news,
        "webhook_sent_at": content.webhook_sent_at.isoformat() if content.webhook_sent_at else None,
    }


@router.post("/{product_id}/generate")
def generate_content(
    product_id: str, req: GenerateContentRequest, db: Session = Depends(get_db)
) -> dict:
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return generate_and_save_content(
        db,
        product,
        dispatch_webhook=req.dispatch_webhook,
        tone=req.tone,
        api_key=req.api_key,
    )


@router.post("/{product_id}/builder/save")
def save_builder_state(
    product_id: str, req: SaveBuilderStateRequest, db: Session = Depends(get_db)
) -> dict:
    product, content, _ = _ensure_content_and_state(db, product_id)
    new_state = req.builder_state
    new_html = render_8section_detail_html(product, new_state)

    content.builder_state = new_state
    content.detail_html = new_html
    if new_state.get("seo_title"):
        content.seo_title = str(new_state["seo_title"])
    db.commit()
    db.refresh(content)

    return {
        "product_id": product.id,
        "seo_title": content.seo_title,
        "detail_html": content.detail_html,
        "builder_state": content.builder_state,
    }


@router.post("/{product_id}/builder/generate-image")
def generate_section_image(
    product_id: str, req: GenerateSectionImageRequest, db: Session = Depends(get_db)
) -> dict:
    product, content, state = _ensure_content_and_state(db, product_id)
    sections = dict(state.get("sections") or {})
    if req.section_key not in sections:
        raise HTTPException(status_code=400, detail=f"알 수 없는 섹션 키: {req.section_key}")

    sec = dict(sections[req.section_key])
    prompt = (req.prompt or sec.get("imagePrompt") or f"{product.product_name} 감성 실사 사진").strip()
    aspect_ratio = req.aspect_ratio or sec.get("aspectRatio") or "4:3"

    try:
        gen_result = generate_section_photo_with_gemini(
            product=product,
            section_key=req.section_key,
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            api_key=req.api_key,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))

    sec["generatedImage"] = gen_result["image_url"]
    sec["imagePrompt"] = prompt
    sec["aspectRatio"] = aspect_ratio
    sec["imageMode"] = "generated"
    sections[req.section_key] = sec

    updated_state = {**state, "sections": sections}
    updated_html = render_8section_detail_html(product, updated_state)

    content.builder_state = updated_state
    content.detail_html = updated_html
    db.commit()
    db.refresh(content)

    return {
        "product_id": product.id,
        "section_key": req.section_key,
        "image_url": gen_result["image_url"],
        "model": gen_result["model"],
        "width": gen_result["width"],
        "height": gen_result["height"],
        "detail_html": content.detail_html,
        "builder_state": content.builder_state,
    }


@router.post("/{product_id}/builder/compose-cutout")
def compose_cutout_image(
    product_id: str, req: ComposeCutoutRequest, db: Session = Depends(get_db)
) -> dict:
    product, content, state = _ensure_content_and_state(db, product_id)
    source = (
        req.source_image_url
        or (product.image_urls or [""])[0]
        or state.get("hero_source_image")
        or ""
    )
    if not source:
        raise HTTPException(status_code=400, detail="합성할 상품 원본 이미지가 없습니다.")

    try:
        comp_result = compose_product_cutout_studio(
            source_url_or_path=source,
            product_code=product.supplier_product_code,
            aspect_ratio=req.aspect_ratio or "4:3",
            section_key=f"cutout_{req.section_key}",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    sections = dict(state.get("sections") or {})
    if req.section_key in sections:
        sec = dict(sections[req.section_key])
        sec["generatedImage"] = comp_result["image_url"]
        sec["aspectRatio"] = req.aspect_ratio or sec.get("aspectRatio") or "4:3"
        sec["imageMode"] = "generated"
        sections[req.section_key] = sec

    updated_state = {**state, "cutout_image": comp_result["image_url"], "sections": sections}
    updated_html = render_8section_detail_html(product, updated_state)

    content.builder_state = updated_state
    content.detail_html = updated_html
    db.commit()
    db.refresh(content)

    return {
        "product_id": product.id,
        "section_key": req.section_key,
        **comp_result,
        "detail_html": content.detail_html,
        "builder_state": content.builder_state,
    }


@router.post("/{product_id}/shortform/plan")
def plan_drama_shortform_scenario(
    product_id: str, req: PlanDramaShortformRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 에이전트가 드라마형 숏폼 시나리오·장면별 자막 초안을 기획해 편집 가능한 형태로 반환."""
    from app.engines.shortform_generator import (
        _load_product_reference_image,
        generate_drama_scenario,
    )

    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    content = db.query(ProductContent).filter(ProductContent.product_id == product_id).first()
    extra_imgs: list[str] = []
    if content and isinstance(content.builder_state, dict):
        hero_src = content.builder_state.get("hero_source_image")
        if hero_src:
            extra_imgs.append(str(hero_src))

    ref_loaded = _load_product_reference_image(product, extra_urls=extra_imgs)
    ref_bytes, ref_mime = ref_loaded if ref_loaded else (None, "image/jpeg")

    scenario = generate_drama_scenario(
        product=product,
        ref_image_bytes=ref_bytes,
        ref_mime=ref_mime,
        api_key=req.api_key,
        user_concept=req.user_concept,
        custom_subtitles=req.subtitles,
        custom_dialogues=req.dialogues,
        custom_title=req.drama_title,
        custom_cta_text=req.store_cta_text,
        bgm_mood=req.bgm_mood,
    )
    return {
        "product_id": product.id,
        "scenario": scenario,
    }


@router.post("/{product_id}/shortform/generate")
def generate_drama_shortform_video(
    product_id: str, req: GenerateDramaShortformRequest, db: Session = Depends(get_db)
) -> dict:
    """실제 판매 상품 이미지를 반영한 드라마·영화형 실사 숏폼 영상(MP4+상단 GIF)을 생성하고 상세페이지 상단에 결합."""
    from app.engines.shortform_generator import (
        ShortformGenerationError,
        generate_drama_shortform_for_product,
        get_saved_raw_clips,
    )

    product, content, state = _ensure_content_and_state(db, product_id)
    extra_imgs: list[str] = []
    if state.get("hero_source_image"):
        extra_imgs.append(str(state["hero_source_image"]))

    # Mark GENERATING immediately so navigating away and returning still reflects active background progress
    in_prog_state = dict(state)
    in_prog_sf = dict(in_prog_state.get("top_shortform") or {})
    in_prog_sf["status"] = "GENERATING"
    in_prog_sf["failure_reason"] = None
    in_prog_state["top_shortform"] = in_prog_sf
    content.builder_state = in_prog_state
    db.commit()

    try:
        sf_result = generate_drama_shortform_for_product(
            product=product,
            api_key=req.api_key,
            custom_scenario=req.scenario_text,
            custom_subtitles=req.subtitles,
            custom_dialogues=req.dialogues,
            custom_title=req.drama_title,
            custom_cta_text=req.store_cta_text,
            bgm_mood=req.bgm_mood,
            duration_seconds=req.duration_seconds,
            aspect_ratio=req.aspect_ratio,
            extra_reference_images=extra_imgs,
            include_dialogue=req.include_dialogue,
            include_subtitles=req.include_subtitles,
        )
    except ShortformGenerationError as exc:
        # Record FAILED state + any archived paid raw clips so zero-cost ($0) remaster recovery is available
        _, saved_raw_urls = get_saved_raw_clips(product)
        failed_state = dict(state)
        prev_sf = dict(failed_state.get("top_shortform") or {})
        prev_sf["status"] = "FAILED"
        prev_sf["failure_reason"] = str(exc)
        prev_sf["has_saved_raw_clips"] = bool(saved_raw_urls)
        prev_sf["raw_clip_urls"] = saved_raw_urls
        failed_state["top_shortform"] = prev_sf
        content.builder_state = failed_state
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        _, saved_raw_urls = get_saved_raw_clips(product)
        failed_state = dict(state)
        prev_sf = dict(failed_state.get("top_shortform") or {})
        prev_sf["status"] = "FAILED"
        prev_sf["failure_reason"] = str(exc)
        prev_sf["has_saved_raw_clips"] = bool(saved_raw_urls)
        prev_sf["raw_clip_urls"] = saved_raw_urls
        failed_state["top_shortform"] = prev_sf
        content.builder_state = failed_state
        db.commit()
        raise HTTPException(status_code=502, detail=f"드라마 실사 숏폼 생성 실패: {exc}")

    top_shortform_meta: dict[str, Any] = {
        "status": "COMPLETED",
        "failure_reason": None,
        "drama_title": sf_result.drama_title,
        "curiosity_line": sf_result.curiosity_line,
        "scenario_summary": sf_result.scenario_summary,
        "store_cta_text": sf_result.store_cta_text,
        "bgm_mood": sf_result.bgm_mood,
        "agent_logs": sf_result.agent_logs,
        "gif_url": sf_result.gif_url,
        "gif_local_path": sf_result.gif_local_path,
        "video_url": sf_result.video_url,
        "video_local_path": sf_result.video_local_path,
        "first_frame_url": sf_result.first_frame_url,
        "raw_clip_urls": sf_result.raw_clip_urls,
        "has_saved_raw_clips": sf_result.has_saved_raw_clips,
        "engine": sf_result.engine,
        "duration_seconds": sf_result.duration_seconds,
        "scenes": sf_result.scenes,
        "cdn_url": "",
    }
    updated_state = {**state, "top_shortform": top_shortform_meta}
    updated_html = render_8section_detail_html(product, updated_state)

    updated_script = dict(content.shortform_script or {})
    updated_script.update(
        {
            "duration_seconds": sf_result.duration_seconds,
            "drama_title": sf_result.drama_title,
            "curiosity_line": sf_result.curiosity_line,
            "scenario_summary": sf_result.scenario_summary,
            "hook_0_3s": sf_result.hook_0_3s,
            "body_3_12s": sf_result.body_3_12s,
            "cta_12_15s": sf_result.cta_12_15s,
            "scenes": sf_result.scenes,
            "gif_url": sf_result.gif_url,
            "video_url": sf_result.video_url,
            "engine": sf_result.engine,
        }
    )

    content.builder_state = updated_state
    content.shortform_script = updated_script
    content.detail_html = updated_html
    db.commit()
    db.refresh(content)

    return {
        "product_id": product.id,
        "shortform": sf_result.to_dict(),
        "detail_html": content.detail_html,
        "builder_state": content.builder_state,
        "shortform_script": content.shortform_script,
    }


@router.post("/{product_id}/shortform/remaster")
def remaster_drama_shortform(
    product_id: str,
    req: RemasterDramaShortformRequest,
    db: Session = Depends(get_db),
) -> dict:
    """Zero-token ($0) safety-net remaster using archived paid Act 1 / Act 2 raw clips."""
    from app.engines.shortform_generator import (
        ShortformGenerationError,
        remaster_drama_shortform_from_saved_clips,
    )

    product, content, state = _ensure_content_and_state(db, product_id)
    extra_imgs: list[str] = []
    if state.get("hero_source_image"):
        extra_imgs.append(str(state["hero_source_image"]))

    try:
        sf_result = remaster_drama_shortform_from_saved_clips(
            product=product,
            existing_state=state,
            custom_title=req.drama_title,
            custom_cta_text=req.store_cta_text,
            bgm_mood=req.bgm_mood,
            aspect_ratio=req.aspect_ratio,
            extra_reference_images=extra_imgs,
        )
    except ShortformGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"보관 원본 무료 재합성 실패: {exc}")

    top_shortform_meta: dict[str, Any] = {
        "status": "COMPLETED",
        "failure_reason": None,
        "drama_title": sf_result.drama_title,
        "curiosity_line": sf_result.curiosity_line,
        "scenario_summary": sf_result.scenario_summary,
        "store_cta_text": sf_result.store_cta_text,
        "bgm_mood": sf_result.bgm_mood,
        "agent_logs": sf_result.agent_logs,
        "gif_url": sf_result.gif_url,
        "gif_local_path": sf_result.gif_local_path,
        "video_url": sf_result.video_url,
        "video_local_path": sf_result.video_local_path,
        "first_frame_url": sf_result.first_frame_url,
        "raw_clip_urls": sf_result.raw_clip_urls,
        "has_saved_raw_clips": sf_result.has_saved_raw_clips,
        "engine": sf_result.engine,
        "duration_seconds": sf_result.duration_seconds,
        "scenes": sf_result.scenes,
        "cdn_url": "",
    }
    updated_state = {**state, "top_shortform": top_shortform_meta}
    updated_html = render_8section_detail_html(product, updated_state)

    updated_script = dict(content.shortform_script or {})
    updated_script.update(
        {
            "duration_seconds": sf_result.duration_seconds,
            "drama_title": sf_result.drama_title,
            "curiosity_line": sf_result.curiosity_line,
            "scenario_summary": sf_result.scenario_summary,
            "scenes": sf_result.scenes,
            "gif_url": sf_result.gif_url,
            "video_url": sf_result.video_url,
            "engine": sf_result.engine,
        }
    )

    content.builder_state = updated_state
    content.shortform_script = updated_script
    content.detail_html = updated_html
    db.commit()
    db.refresh(content)

    return {
        "product_id": product.id,
        "shortform": sf_result.to_dict(),
        "detail_html": content.detail_html,
        "builder_state": content.builder_state,
        "shortform_script": content.shortform_script,
    }


@router.post("/{product_id}/publish/naver")
def publish_to_naver_smartstore(
    product_id: str,
    req: PublishNaverRequest,
    db: Session = Depends(get_db),
) -> dict:
    """Upload detail/hero images + top drama shortform to Naver CDN and register via Naver Commerce API v2."""
    from app.adapters.naver_commerce import NaverCommerceClient

    product, content, state = _ensure_content_and_state(db, product_id)

    # Strict live-hold guard: block SmartStore live if drama shortform failed
    top_sf = state.get("top_shortform") if isinstance(state, dict) else None
    if isinstance(top_sf, dict) and top_sf.get("status") == "FAILED":
        raise HTTPException(
            status_code=400,
            detail=(
                "숏폼 영상 생성이 실패한 상태라 스마트스토어 라이브를 보류했습니다. "
                f"실패 사유: {top_sf.get('failure_reason') or '실사 숏폼 영상 생성 오류'}"
            ),
        )

    client = NaverCommerceClient()
    if not client.is_configured():
        raise HTTPException(
            status_code=400,
            detail="네이버 커머스 API 키(NAVER_CLIENT_ID / NAVER_CLIENT_SECRET)가 .env에 설정되어 있지 않습니다.",
        )

    existing_origin_no = (
        None
        if req.force_new
        else (product.specs or {}).get("스마트스토어원상품번호")
    )

    try:
        result = client.publish_product(
            product=product,
            content=content,
            leaf_category_id=req.leaf_category_id,
            display_status=req.display_status,
            existing_origin_product_no=existing_origin_no,
            render_mode="full_image",
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))

    # Persist registration IDs & permanent top shortform CDN URL
    specs = dict(product.specs or {})
    if result.get("origin_product_no"):
        specs["스마트스토어원상품번호"] = result["origin_product_no"]
    if result.get("smartstore_channel_product_no"):
        specs["스마트스토어상품번호"] = result["smartstore_channel_product_no"]
    if result.get("shortform_cdn_url"):
        specs["상단숏폼CDN"] = result["shortform_cdn_url"]
        st = dict(content.builder_state or {})
        tsf = dict(st.get("top_shortform") or {})
        tsf["cdn_url"] = result["shortform_cdn_url"]
        tsf["status"] = "COMPLETED"
        st["top_shortform"] = tsf
        content.builder_state = st
        content.detail_html = render_8section_detail_html(product, st)
    product.specs = specs
    if product.status == "PENDING":
        product.status = "ACTIVE"
    db.commit()
    db.refresh(product)

    from app.adapters.notifications import send_telegram_alert

    action_kr = "신규 등록" if result.get("status") == "PUBLISHED" else "수정 업데이트"
    tg_msg = (
        f"📦 상품명: {result.get('product_title') or product.product_name}\n"
        f"🏷️ 카테고리: {result.get('category_name') or '-'}\n"
        f"💰 단품 무료배송가: {int(result.get('sale_price') or 0):,}원 (1+1 합배송 {int(result.get('bundle_option_price') or 0):,}원)\n"
        f"🖼️ 상세 통이미지: {result.get('detail_slice_count', 0)}슬라이스 / 원상품번호 #{result.get('origin_product_no')}\n"
        f"🔗 스마트스토어 관리: {result.get('seller_center_url') or '-'}\n"
        f"👉 스튜디오: https://babting22.github.io/ruahpick-autocommerce/content/"
    )
    tg = send_telegram_alert(
        title=f"스마트스토어 상품 {action_kr} 완료",
        message=tg_msg,
        severity="SUCCESS",
    )

    return {
        "product_id": product.id,
        "telegram_notified": tg.success,
        **result,
    }


@router.get("/export/excel")
def download_solution_excel(
    profile: Literal["SABANGNET", "FLEXG"] = "SABANGNET",
    db: Session = Depends(get_db),
) -> Response:
    products = db.query(Product).filter(Product.status.in_(["PENDING", "ACTIVE"])).all()
    if not products:
        raise HTTPException(status_code=400, detail="내보낼 상품이 없습니다.")

    items = [(p, p.content) for p in products]
    excel_bytes = export_products_to_excel(items, profile=profile)
    filename = f"auto_commerce_{profile.lower()}_export.xlsx"

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
