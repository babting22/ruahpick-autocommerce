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


@router.post("/{product_id}/publish/naver")
def publish_to_naver_smartstore(
    product_id: str,
    req: PublishNaverRequest,
    db: Session = Depends(get_db),
) -> dict:
    """Upload detail/hero images to Naver CDN and register the product via Naver Commerce API v2."""
    from app.adapters.naver_commerce import NaverCommerceClient

    product, content, _state = _ensure_content_and_state(db, product_id)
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

    # Persist registration IDs in product.specs metadata (auto-filtered from customer HTML)
    specs = dict(product.specs or {})
    if result.get("origin_product_no"):
        specs["스마트스토어원상품번호"] = result["origin_product_no"]
    if result.get("smartstore_channel_product_no"):
        specs["스마트스토어상품번호"] = result["smartstore_channel_product_no"]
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
