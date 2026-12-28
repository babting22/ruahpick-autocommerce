"""[Module 3] Detail Page & Shortform Content Auto-Generator (content_generator.py).

Generates:
1. 5-section standardized HTML detail page via Jinja2 (autoescape=True):
   [1] Hook Banner -> [2] 3 USPs -> [3] Specs & Option Comparison -> [4] FAQ -> [5] Delivery/Refund Policy
2. 15-second shortform video script (Hook-Body-CTA) & Card News JSON for Reels/Shorts/TikTok
3. Bulk Excel (.xlsx) export for integrated management solutions (Sabangnet / FlexG)
4. SNS scheduled publishing webhook delivery (Make / n8n)

Uses official `google-genai` SDK (`client.interactions.create`, model=`gemini-4-hydrogen`)
when `GEMINI_API_KEY` is configured, and cleanly falls back to a deterministic Korean template
generator for offline/dry-run testing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, select_autoescape
import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.adapters.notifications import DispatchResult, dispatch_sns_webhook
from app.adapters.suppliers import DomemaeLiveAdapter, MockSupplierAdapter, OwnerclanLiveAdapter
from app.config import WORKSPACE_ROOT, get_settings
from app.db.models import Product, ProductContent
from app.engines.detail_builder_8step import (
    ASPECT_SPECS,
    SECTION_META,
    auto_populate_section_images,
    build_8section_with_gemini,
    build_smart_8section_state,
    render_8section_detail_html,
)
from app.engines.image_generator import get_product_generated_assets


TEMPLATES_DIR = WORKSPACE_ROOT / "templates"
EXPORT_PROFILES_PATH = TEMPLATES_DIR / "export_profiles.json"


class HookBannerContent(BaseModel):
    eyebrow: str = Field(..., description="짧은 주목 배지 문구")
    headline: str = Field(..., description="상단 후킹 헤드라인")
    subheadline: str = Field(..., description="문제 공감 및 핵심 해결책 서브카피")


class USPItem(BaseModel):
    title: str = Field(..., description="핵심 소구점 제목")
    description: str = Field(..., description="구체적 혜택 설명")


class FAQItem(BaseModel):
    question: str = Field(..., description="자주 묻는 질문")
    answer: str = Field(..., description="친절하고 명확한 답변")


class PolicyNotice(BaseModel):
    shipping_notice: str = Field(..., description="출고 및 배송 일정 안내")
    exchange_refund_notice: str = Field(..., description="교환 및 반품 규정 안내")


class ShortformScript(BaseModel):
    duration_seconds: int = Field(default=15)
    hook_0_3s: str = Field(..., description="0~3초 시선 강탈 오프닝 대사/자막")
    body_3_12s: str = Field(..., description="3~12초 제품 시연 및 1+1 혜택 어필")
    cta_12_15s: str = Field(..., description="12~15초 구매/프로필 링크 행동 유도")
    visual_cues: list[str] = Field(default_factory=list, description="장면별 촬영/편집 가이드")
    hashtags: list[str] = Field(default_factory=list, description="SNS 해시태그")


class CardNewsSlide(BaseModel):
    slide_no: int
    headline: str
    body: str


class LifestyleScene(BaseModel):
    title: str = Field(..., description="라이프스타일 연출 상황 (예: 아늑한 거실 소파 휴식 컷, 모던 오피스 책상 컷)")
    scene_description: str = Field(..., description="배경 조명, 소품, 착용 모델 연출 가이드")
    prompt_for_image_gen: str = Field(..., description="Nano Banana / Imagen 3 생성용 영문 포토슛 프롬프트")


class GeneratedContentPayload(BaseModel):
    """Structured output schema enforced via Gemini Interactions API."""

    seo_title: str = Field(..., description="스마트스토어/쿠팡 SEO 최적화 상품명")
    hook_banner: HookBannerContent
    usps: list[USPItem] = Field(..., min_length=3, max_length=3)
    faqs: list[FAQItem] = Field(..., min_length=3, max_length=5)
    policy: PolicyNotice
    shortform_script: ShortformScript
    card_news: list[CardNewsSlide] = Field(..., min_length=4, max_length=7)
    lifestyle_scenes: list[LifestyleScene] = Field(
        default_factory=list,
        description="상품 실제 착용 및 감성 배경 연출 컷 가이드 (최소 2개)",
    )
    supplier_translated_desc: str = Field(
        default="",
        description="도매처 원본 상세페이지의 특장점/스펙/사용법을 자연스러운 한국어 구매 가이드로 재가공한 설명 문구",
    )
    color_options: list[str] = Field(
        default_factory=list,
        description="상품 컬러/옵션 팔레트 배지 목록",
    )
    detail_caption: str = Field(
        default="",
        description="소재 및 마감 디테일 클로즈업 컷 하단 캡션",
    )


def _build_fallback_payload(product: Product) -> GeneratedContentPayload:
    """Deterministic high-quality Korean marketing copy when GEMINI_API_KEY is unset."""
    specs = sanitize_customer_specs(product.specs)
    spec_summary = ", ".join(f"{k} {v}" for k, v in list(specs.items())[:3]) or "실용적인 프리미엄 구성"
    bundle_discount = max(0, (product.hook_option_price * 2) - product.main_option_price)
    kc_line = (
        f"국내 공식 KC 안전인증({product.kc_cert_number})을 완료한 안전한 제품입니다."
        if product.kc_cert_number
        else "엄격한 품질 검수를 거쳐 안심하고 사용하실 수 있습니다."
    )

    return GeneratedContentPayload(
        seo_title=f"[무료배송] {product.product_name} 1+1 합배송 특가",
        hook_banner=HookBannerContent(
            eyebrow=f"MD 강력추천 · {product.category} 베스트셀러",
            headline=f"매일 쓰는 {product.product_name}, 이제 합리적인 가격에 제대로 바꾸세요",
            subheadline=f"{spec_summary} — 전 상품 무료배송 + 1+1 합배송 {bundle_discount:,}원 즉시 할인 혜택까지!",
        ),
        usps=[
            USPItem(
                title="체감되는 핵심 스펙과 실용성",
                description=f"{spec_summary} 설계로 일상의 불편함을 한 번에 해결해 드립니다.",
            ),
            USPItem(
                title="배송비 걱정 ZERO · 1+1 합배송 초특가",
                description=(
                    f"단품도 100% 무료배송! 1+1 주력 세트 선택 시 합배송 절감 혜택 "
                    f"{bundle_discount:,}원을 즉시 할인받아 가장 합리적으로 구매할 수 있습니다."
                ),
            ),
            USPItem(
                title="검증된 안전성과 빠른 당일 출고",
                description=f"{kc_line} 평일 오후 2시 이전 주문 시 당일 출고를 원칙으로 신속 배송됩니다.",
            ),
        ],
        faqs=[
            FAQItem(
                question="주문 후 배송은 얼마나 걸리나요?",
                answer="평일 오후 2시 이전 결제 완료 건은 당일 출고되며, 평균 1~2영업일 내 수령 가능합니다.",
            ),
            FAQItem(
                question="1+1 세트를 구매하면 정말 추가 할인이 되나요?",
                answer=(
                    f"네! 동일 공급처 합배송으로 절감되는 배송비 혜택을 고객님께 돌려드려 "
                    f"단품 2개 구매 대비 {bundle_discount:,}원 더 저렴하게 구매하실 수 있습니다."
                ),
            ),
            FAQItem(
                question="제품에 하자가 있거나 단순 변심 시 교환·반품이 가능한가요?",
                answer="수령 후 7일 이내 미개봉 시 단순 변심 반품 가능하며, 초기 불량/파손 건은 사진 확인 후 전액 무상 교환·환불해 드립니다.",
            ),
        ],
        policy=PolicyNotice(
            shipping_notice="평일 오후 2시 이전 주문 확인 건 당일 출고 (택배사 사정에 따라 1~3영업일 소요).",
            exchange_refund_notice="상품 수령일로부터 7일 이내 교환/반품 접수 가능 (단순 변심 시 왕복 배송비 고객 부담, 불량/오배송 시 판매자 전액 부담).",
        ),
        shortform_script=ShortformScript(
            duration_seconds=15,
            hook_0_3s=f"아직도 {product.category} 비싸게 사고 계신가요? 이거 하나로 끝내세요!",
            body_3_12s=(
                f"{product.product_name}! {spec_summary} 스펙에 단품도 무료배송인데, "
                f"1+1 합배송으로 담으면 {bundle_discount:,}원 추가 할인까지 바로 적용됩니다."
            ),
            cta_12_15s="오늘만 열리는 무료배송 특가, 지금 고정 댓글 링크에서 바로 확인하세요!",
            visual_cues=[
                "0~3초: 기존 불편 상황 클로즈업 → 제품 언박싱 컷 전환",
                "3~9초: 핵심 기능 3가지 빠른 컷 편집 + 스펙 자막 오버레이",
                "9~12초: 단품 vs 1+1 가격 비교 그래픽 강조",
                "12~15초: '무료배송 + 1+1 할인' 배너와 함께 고정 댓글 유도",
            ],
            hashtags=[
                "#생활꿀템",
                "#가성비추천",
                "#무료배송",
                "#원플러스원",
                f"#{product.category}",
            ],
        ),
        card_news=[
            CardNewsSlide(
                slide_no=1,
                headline=f"요즘 난리난 {product.category} 꿀템!",
                body=f"{product.product_name}, 왜 재구매가 쏟아질까요?",
            ),
            CardNewsSlide(
                slide_no=2,
                headline="핵심 스펙 한눈에 보기",
                body=f"{spec_summary} — 실사용 만족도를 높인 디테일",
            ),
            CardNewsSlide(
                slide_no=3,
                headline="안심할 수 있는 품질 기준",
                body=kc_line,
            ),
            CardNewsSlide(
                slide_no=4,
                headline="똑똑한 구매 꿀팁: 1+1 합배송",
                body=f"단품 {product.hook_option_price:,}원 → 1+1 세트 {product.main_option_price:,}원 ({bundle_discount:,}원 즉시 할인!)",
            ),
            CardNewsSlide(
                slide_no=5,
                headline="전 상품 무료배송으로 만나보세요",
                body="프로필 링크에서 오늘의 특가를 바로 확인해 보세요.",
            ),
        ],
        lifestyle_scenes=[
            LifestyleScene(
                title=f"아늑한 일상 속 {product.category} 연출 컷",
                scene_description="따뜻한 자연광이 비치는 실내 공간에서 제품의 부드러운 촉감과 실용성을 강조한 감성 라이프스타일 컷",
                prompt_for_image_gen=f"Editorial commercial lifestyle photo of {product.product_name}, cozy warm aesthetic, minimalist Scandinavian interior, cinematic lighting, 8k resolution",
            ),
            LifestyleScene(
                title="모던 데스크 & 휴대 실사용 컷",
                scene_description="사무실 데스크 및 일상 외출 시 편리하게 휴대하며 실사용하는 모던한 연출 컷",
                prompt_for_image_gen=f"High-end product photography of {product.product_name} in modern daily use, natural soft lighting, clean composition, premium texture details",
            ),
        ],
        supplier_translated_desc=(
            f"본 제품은 엄선된 도매 공급처의 정품으로, {spec_summary} 특성을 갖추고 있습니다. "
            "상세 이미지에서 확인 가능한 세부 마감 및 편의 기능을 국내 소비자의 눈높이에 맞춰 검수 후 발송해 드립니다."
        ),
    )


def generate_copy_with_gemini(
    product: Product,
    api_key: str | None = None,
    model_name: str | None = None,
    supplier_raw_text: str | None = None,
) -> tuple[GeneratedContentPayload, str]:
    """Generate structured copy via OpenRouter or Google Gemini API.

    Returns (payload, engine_mode) where engine_mode is 'OPENROUTER_LIVE', 'GEMINI_LIVE', or 'OFFLINE_FALLBACK'.
    """
    from app.adapters.openrouter import openrouter_chat_completion, resolve_ai_provider_and_key

    settings = get_settings()
    provider, resolved_key = resolve_ai_provider_and_key(api_key)
    resolved_model = (model_name or settings.gemini_model or "gemini-4-hydrogen").strip()

    if not resolved_key:
        return _build_fallback_payload(product), "OFFLINE_FALLBACK"

    bundle_discount = max(0, (product.hook_option_price * 2) - product.main_option_price)

    supplier_context = ""
    if supplier_raw_text:
        supplier_context = (
            f"\n- 도매처 원본 상세페이지 설명/문구 (번역 및 한국어 재가공용):\n\"\"\"\n{supplier_raw_text[:2000]}\n\"\"\"\n"
            "위 도매처 원문에서 외래어/번역투를 다듬고, 장점과 스펙, 사용 시 주의사항을 한국 소비자가 이해하기 쉬운 "
            "자연스럽고 신뢰감 있는 문장으로 정리하여 `supplier_translated_desc` 필드에 담아주세요.\n"
        )

    from app.engines.detail_builder_8step import _has_real_kc_cert

    kc_label = (
        product.kc_cert_number
        if _has_real_kc_cert(product.kc_cert_number)
        else "해당없음 (KC 인증 문구 언급 금지)"
    )

    prompt = (
        "당신은 한국 스마트스토어·쿠팡 상위 1% 전환율 전문 이커머스 카피라이터이자 비주얼 디렉터입니다.\n"
        "도매 공급사의 투박한 배너, 전화번호, 공지사항을 배제하고, "
        "상품명과 실제 특징·소재·용도에 100% 맞춘 설득력 높은 한국어 상세페이지 카피와 "
        "15초 숏폼 대본(Hook-Body-CTA), 카드뉴스(5장), "
        "그리고 소비자의 구매욕을 자극할 라이프스타일 배경 및 실착용 연출 컷 가이드(lifestyle_scenes 2개 이상)를 "
        "JSON 스키마에 맞춰 생성하세요. (실제 없는 KC인증·기능은 절대 창작 금지)\n\n"
        f"- 상품명: {product.product_name}\n"
        f"- 카테고리: {product.category}\n"
        f"- 1번 미끼 옵션가(단품, 무료배송): {product.hook_option_price:,}원\n"
        f"- 2번 주력 옵션가(1+1 합배송, {bundle_discount:,}원 할인): {product.main_option_price:,}원\n"
        f"- KC 인증번호: {kc_label}\n"
        f"- 상세 스펙: {json.dumps(sanitize_customer_specs(product.specs), ensure_ascii=False)}\n"
        f"{supplier_context}"
    )

    if provider == "openrouter":
        try:
            schema_hint = json.dumps(GeneratedContentPayload.model_json_schema(), ensure_ascii=False)
            or_prompt = f"{prompt}\n\n반드시 아래 JSON 스키마를 정확히 따르는 순수 JSON 객체만 출력하세요:\n{schema_hint}"
            raw_text, _used_model = openrouter_chat_completion(
                api_key=resolved_key,
                prompt=or_prompt,
                json_mode=True,
                timeout=45,
            )
            cleaned_json = re.sub(r"```json\s*|```\s*", "", raw_text, flags=re.IGNORECASE).strip()
            start = cleaned_json.find("{")
            end = cleaned_json.rfind("}")
            if start >= 0 and end > start:
                cleaned_json = cleaned_json[start : end + 1]
            payload = GeneratedContentPayload.model_validate_json(cleaned_json)
            return payload, "OPENROUTER_LIVE"
        except Exception as e:
            print(f"OpenRouter copy invocation fallback triggered: {e}")
            return _build_fallback_payload(product), "OFFLINE_FALLBACK"

    from google import genai

    client = genai.Client(api_key=resolved_key)

    try:
        interaction = client.interactions.create(
            model=resolved_model,
            input=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema_": GeneratedContentPayload.model_json_schema(),
            },
        )
        raw_text = interaction.output_text
        if not raw_text:
            return _build_fallback_payload(product), "OFFLINE_FALLBACK"

        payload = GeneratedContentPayload.model_validate_json(raw_text)
        return payload, "GEMINI_LIVE"
    except Exception as e:
        print(f"Gemini API invocation fallback triggered: {e}")
        # Auto-fallback to server .env OPENROUTER_API_KEY if an explicit/stale Gemini key failed
        server_or = (settings.openrouter_api_key or "").strip()
        if server_or:
            try:
                schema_hint = json.dumps(GeneratedContentPayload.model_json_schema(), ensure_ascii=False)
                or_prompt = f"{prompt}\n\n반드시 아래 JSON 스키마를 정확히 따르는 순수 JSON 객체만 출력하세요:\n{schema_hint}"
                raw_text, _used_model = openrouter_chat_completion(
                    api_key=server_or,
                    prompt=or_prompt,
                    json_mode=True,
                    timeout=45,
                )
                cleaned_json = re.sub(r"```json\s*|```\s*", "", raw_text, flags=re.IGNORECASE).strip()
                start = cleaned_json.find("{")
                end = cleaned_json.rfind("}")
                if start >= 0 and end > start:
                    cleaned_json = cleaned_json[start : end + 1]
                payload = GeneratedContentPayload.model_validate_json(cleaned_json)
                return payload, "OPENROUTER_LIVE"
            except Exception as or_e:
                print(f"OpenRouter copy fallback also skipped: {or_e}")
        return _build_fallback_payload(product), "OFFLINE_FALLBACK"


def sanitize_customer_specs(specs: dict[str, Any] | None) -> dict[str, Any]:
    """Filter out wholesale internal keys (공급사, 도매매, 배송조건, 원문링크, id, code, url).

    Retains only authentic consumer-facing product specs (e.g. 소재, 사이즈, 중량, 원산지, 색상, 구성).
    """
    if not specs:
        return {}
    banned_keywords = [
        "도매", "도매매", "도매꾹", "오너클랜", "온채널", "공급사", "원문", "원문링크", "링크", "url",
        "배송조건", "상품번호", "코드", "id", "비고", "수수료", "공급가", "마진",
        "시중", "판매처", "시장검증", "시장조회", "기준가", "가격정책", "추천스마트스토어"
    ]
    cleaned = {}
    for k, v in specs.items():
        k_lower = str(k).lower().strip()
        if any(b in k_lower for b in banned_keywords):
            continue
        cleaned[str(k).strip()] = v
    return cleaned


def render_5step_detail_html(
    product: Product,
    payload: GeneratedContentPayload,
    supplier_detail_images: list[str] | None = None,
) -> str:
    """Render the standardized 5-section HTML detail page with Jinja2 autoescaping."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("detail_page_5step.html")
    bundle_discount = max(0, (product.hook_option_price * 2) - product.main_option_price)
    hero_image_url = (product.image_urls or [None])[0]
    cleaned_specs = sanitize_customer_specs(product.specs)

    # Decorate lifestyle scenes with distinct per-product AI generated visuals
    lifestyle_scenes = payload.lifestyle_scenes or []
    generated_assets = get_product_generated_assets(product.supplier_product_code)
    candidate_imgs: list[str] = list(generated_assets["scene_images"])

    if not candidate_imgs:
        if hero_image_url:
            candidate_imgs.append(hero_image_url)
        if supplier_detail_images:
            for simg in supplier_detail_images:
                if simg not in candidate_imgs:
                    candidate_imgs.append(simg)

    detail_texture_image = generated_assets["detail_texture_image"]
    color_options = payload.color_options or ["단품 1P 무료배송", "1+1 합배송 특가"]
    detail_caption = (
        payload.detail_caption
        or f"{product.product_name} — 섬세한 마감과 실사용 편의성을 강조한 디테일 컷"
    )

    return template.render(
        seo_title=payload.seo_title,
        hook_banner=payload.hook_banner,
        usps=payload.usps,
        faqs=payload.faqs,
        policy=payload.policy,
        category=product.category,
        kc_cert_number=product.kc_cert_number,
        hook_option_price=product.hook_option_price,
        main_option_price=product.main_option_price,
        bundle_discount=bundle_discount,
        specs=cleaned_specs,
        hero_image_url=hero_image_url,
        scene_images=candidate_imgs,
        detail_texture_image=detail_texture_image,
        detail_caption=detail_caption,
        color_options=color_options,
        supplier_detail_images=supplier_detail_images or [],
        supplier_translated_desc=payload.supplier_translated_desc or "",
        lifestyle_scenes=lifestyle_scenes,
    )


def generate_and_save_content(
    db: Session,
    product: Product,
    dispatch_webhook: bool = False,
    webhook_url: str | None = None,
    tone: str = "brand",
    api_key: str | None = None,
) -> dict[str, Any]:
    """Generate 8-section 860px HTML (Ruah Studio engine) + 15s shortform + card news and persist."""
    settings = get_settings()
    code_str = str(product.supplier_product_code or "")
    if code_str.startswith(("ONCH-", "DTOP-", "DSIN-", "CAT-")):
        from app.adapters.catalog_supplier import CatalogSupplierAdapter

        supplier_adapter = CatalogSupplierAdapter()
    elif code_str.startswith("OWN-") or (settings.ownerclan_username and product.supplier_name == "오너클랜"):
        supplier_adapter = OwnerclanLiveAdapter()
    elif (settings.domaemae_api_key and product.supplier_name in ("도매매", "도매꾹")) or code_str.startswith("DOME-"):
        supplier_adapter = DomemaeLiveAdapter()
    else:
        supplier_adapter = MockSupplierAdapter()

    supplier_desc = supplier_adapter.fetch_product_detail_desc(product.supplier_product_code)
    supplier_images = supplier_desc.get("image_urls", [])
    supplier_raw_text = supplier_desc.get("raw_text", "")

    # If product had empty image_urls but supplier detail has images, also update hero image
    if supplier_images and not product.image_urls:
        product.image_urls = [supplier_images[0]]

    # 1. Build 8-section detail-page state (Gemini Web Search + Vision -> Smart Fallback)
    builder_state, builder_mode = build_8section_with_gemini(
        product,
        api_key=api_key,
        supplier_raw_text=supplier_raw_text,
        tone=tone,
    )
    # 1.5 Automatically populate up to 6 rich visual cuts across sections (AI -> Clean Panels -> Studio Cutout)
    builder_state = auto_populate_section_images(
        product,
        builder_state,
        supplier_detail_images=supplier_images,
        api_key=api_key,
        max_auto_slots=6,
    )
    detail_html = render_8section_detail_html(product, builder_state)

    # 2. Generate 15s shortform script & card news
    payload, copy_mode = generate_copy_with_gemini(
        product, api_key=api_key, supplier_raw_text=supplier_raw_text
    )
    seo_title = builder_state.get("seo_title") or payload.seo_title
    engine_mode = builder_mode if "GEMINI_LIVE" in builder_mode else copy_mode

    shortform_dict = payload.shortform_script.model_dump()
    card_news_list = [slide.model_dump() for slide in payload.card_news]

    existing = (
        db.query(ProductContent).filter(ProductContent.product_id == product.id).first()
    )
    # Preserve existing top-of-detail-page drama shortform (including permanent Naver CDN URL)
    if existing and isinstance(existing.builder_state, dict) and existing.builder_state.get("top_shortform"):
        builder_state["top_shortform"] = existing.builder_state["top_shortform"]
        detail_html = render_8section_detail_html(product, builder_state)

    if existing is None:
        content_row = ProductContent(
            product_id=product.id,
            detail_html=detail_html,
            shortform_script=shortform_dict,
            card_news=card_news_list,
            seo_title=seo_title,
            builder_state=builder_state,
        )
        db.add(content_row)
    else:
        content_row = existing
        content_row.detail_html = detail_html
        content_row.shortform_script = shortform_dict
        content_row.card_news = card_news_list
        content_row.seo_title = seo_title
        content_row.builder_state = builder_state

    webhook_result: DispatchResult | None = None
    if dispatch_webhook:
        webhook_payload = {
            "product_id": product.id,
            "supplier_product_code": product.supplier_product_code,
            "seo_title": seo_title,
            "hook_option_price": product.hook_option_price,
            "main_option_price": product.main_option_price,
            "shortform_script": shortform_dict,
            "card_news": card_news_list,
        }
        webhook_result = dispatch_sns_webhook(webhook_payload, webhook_url=webhook_url)
        if webhook_result.success:
            content_row.webhook_sent_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(content_row)

    return {
        "product_id": product.id,
        "engine_mode": engine_mode,
        "seo_title": content_row.seo_title,
        "detail_html": content_row.detail_html,
        "builder_state": content_row.builder_state,
        "section_meta": SECTION_META,
        "aspect_specs": ASPECT_SPECS,
        "shortform_script": content_row.shortform_script,
        "card_news": content_row.card_news,
        "webhook_result": webhook_result.to_dict() if webhook_result else None,
    }


def export_products_to_excel(
    items: list[tuple[Product, ProductContent | None]],
    profile: Literal["SABANGNET", "FLEXG"] = "SABANGNET",
    output_path: Path | None = None,
) -> bytes:
    """Export products & generated 5-step HTML into Sabangnet or FlexG bulk upload .xlsx."""
    profiles = json.loads(EXPORT_PROFILES_PATH.read_text(encoding="utf-8"))
    if profile not in profiles:
        raise ValueError(f"Unsupported export profile: {profile}. Choose from {list(profiles)}")

    prof_cfg = profiles[profile]
    columns: list[str] = prof_cfg["columns"]
    sheet_name: str = prof_cfg["sheet_name"]

    rows: list[list[Any]] = []
    for product, content in items:
        ch_prices = product.channel_prices or {}
        naver_hook = (
            ch_prices.get("NAVER", {}).get("hook_option", {}).get("sale_price")
            or product.hook_option_price
        )
        naver_main = (
            ch_prices.get("NAVER", {}).get("main_option", {}).get("sale_price")
            or product.main_option_price
        )
        coupang_hook = (
            ch_prices.get("COUPANG", {}).get("hook_option", {}).get("sale_price")
            or product.hook_option_price
        )
        coupang_main = (
            ch_prices.get("COUPANG", {}).get("main_option", {}).get("sale_price")
            or product.main_option_price
        )
        option_str = (
            f"1번(단품/미끼): {naver_hook:,}원 | "
            f"2번(1+1 합배송 주력): {naver_main:,}원"
        )
        seo_name = content.seo_title if content and content.seo_title else product.product_name
        html_body = content.detail_html if content else ""
        main_img = (product.image_urls or [""])[0]

        rows.append(
            [
                product.supplier_product_code,
                seo_name,
                product.category,
                product.supplier_name,
                product.supply_price,
                naver_hook,
                naver_main,
                coupang_hook,
                coupang_main,
                "무료배송",
                option_str,
                product.stock_qty,
                product.kc_cert_number or "",
                main_img,
                html_body,
            ]
        )

    df = pd.DataFrame(rows, columns=columns)
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)

    excel_bytes = buf.getvalue()
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(excel_bytes)
    return excel_bytes
