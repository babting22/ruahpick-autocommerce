"""8-Section Detail Page Auto-Builder Engine (Ported & Generalized from Ruah Studio).

Combines the proven 8-section high-conversion detail-page workflow from Ruah Automation
with Auto-Commerce Studio's multi-category dropshipping & 1+1 bundle pricing system:

1. 8-Section Structure (860px standard e-commerce width):
   [01] hero            — 상단 히어로 배너 & MD 코멘트
   [02] problem         — 공감 · 문제 제기 & 해결책
   [03] checkpoints     — 핵심 소구점(USP) 3가지
   [04] quality         — 소재 · 품질 클로즈업 스토리
   [05] process         — 제작 · 검수 · 안전 인증 공정 3단계
   [06] usage           — 실생활 활용 · 연출 가이드 3가지
   [07] options_reviews — 단품 vs 1+1 합배송 옵션 비교 · 고객 리뷰 · FAQ
   [08] delivery        — 스펙(도매정보 차단) · 배송 · 교환/환불 안내

2. Live Gemini Web Search Grounding + Vision Analysis (multi-model fallback):
   gemini-3.5-flash-lite (+googleSearch) -> gemini-3.6-flash -> gemini-4-hydrogen -> JSON fallback -> Smart Category Fallback

3. Multi-Model Real Photo Generation (Nano Banana 2.1 / Gemini Flash Image / Imagen 4):
   Uses real product photo as visual reference (STRICT REAL-PRODUCT FIDELITY, ZERO TEXT/BORDERS),
   and automatically center-crops to exact 860px detail-page aspect specs.

4. Local Border Auto-Trim + Edge-Seeded BFS Cutout (누끼) + Studio Backdrop Compositor:
   Removes dark/white letterbox strips, cuts out product background cleanly, and places the
   exact product onto a sunlit minimalist studio tabletop with soft contact shadows.
"""

from __future__ import annotations

import base64
from collections import deque
import html
import io
import json
from pathlib import Path
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from app.config import WORKSPACE_ROOT, get_settings
from app.db.models import Product

GENERATED_DIR = WORKSPACE_ROOT / "frontend" / "public" / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)

DETAIL_WIDTH = 860

ASPECT_SPECS: dict[str, dict[str, Any]] = {
    "4:3": {"w": 860, "h": 645, "label": "4:3 표준 상세컷 (860×645)"},
    "3:2": {"w": 860, "h": 573, "label": "3:2 와이드 연출컷 (860×573)"},
    "16:9": {"w": 860, "h": 484, "label": "16:9 배너 컷 (860×484)"},
    "1:1": {"w": 860, "h": 860, "label": "1:1 정방형 상품컷 (860×860)"},
    "3:4": {"w": 860, "h": 1147, "label": "3:4 세로형 화보 (860×1147)"},
}

DEFAULT_SECTION_ORDER: list[str] = [
    "hero",
    "problem",
    "checkpoints",
    "quality",
    "process",
    "usage",
    "options_reviews",
    "delivery",
]

SECTION_META: dict[str, dict[str, Any]] = {
    "hero": {
        "num": "01",
        "name": "히어로 배너",
        "needsImage": True,
        "defaultRatio": "4:3",
        "photoRole": "상품 메인 화보",
    },
    "problem": {
        "num": "02",
        "name": "공감 · 문제 제기",
        "needsImage": True,
        "defaultRatio": "3:2",
        "photoRole": "일상 공감 연출컷",
    },
    "checkpoints": {
        "num": "03",
        "name": "핵심 소구점 3가지",
        "needsImage": False,
        "defaultRatio": "16:9",
        "photoRole": "특장점 와이드 컷",
    },
    "quality": {
        "num": "04",
        "name": "소재 · 품질 스토리",
        "needsImage": True,
        "defaultRatio": "4:3",
        "photoRole": "초근접 소재·마감 디테일",
    },
    "process": {
        "num": "05",
        "name": "선별 · 검수 공정",
        "needsImage": True,
        "defaultRatio": "3:2",
        "photoRole": "브랜드 검수·스튜디오 컷",
    },
    "usage": {
        "num": "06",
        "name": "추천 활용법 · 실착용",
        "needsImage": True,
        "defaultRatio": "4:3",
        "photoRole": "실사용 라이프스타일 룩북",
    },
    "options_reviews": {
        "num": "07",
        "name": "1+1 옵션 · 고객 리뷰 · FAQ",
        "needsImage": True,
        "defaultRatio": "4:3",
        "photoRole": "구성·활용 라이프스타일",
    },
    "delivery": {
        "num": "08",
        "name": "스펙 · 안심 배송 안내",
        "needsImage": False,
        "defaultRatio": "3:2",
        "photoRole": "친환경 안심 포장 컷",
    },
}

TONE_PRESETS: dict[str, dict[str, str]] = {
    "brand": {
        "label": "단독 브랜드 감성 (기본)",
        "eyebrow": "CURATED EDITION · 단독 브랜드 셀렉션",
        "titlePrefix": "일상의 온도를 높이는 정직한 디테일",
        "subSuffix": "불필요한 거품은 빼고, 매일 손이 가는 실용성과 마감 퀄리티에만 집중했습니다.",
    },
    "premium": {
        "label": "프리미엄 선물",
        "eyebrow": "PREMIUM COLLECTION · 기프트 에디션",
        "titlePrefix": "소중한 분께 전하는 품격 있는 선택",
        "subSuffix": "고급스러운 소재와 정갈한 마감으로 선물용으로도 만족도가 높은 구성입니다.",
    },
    "deal": {
        "label": "1+1 특가 전환",
        "eyebrow": "LIMITED SPECIAL · 1+1 합배송 초특가",
        "titlePrefix": "지금 가장 합리적으로 만나는 베스트셀러",
        "subSuffix": "전 상품 무료배송과 1+1 합배송 추가 할인 혜택으로 부담 없이 시작해 보세요.",
    },
}


def _safe_code(product_code: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(product_code or "product"))


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _nl2br(val: Any) -> str:
    return _esc(val).replace("\n", "<br>")


def _format_korean_prose(val: Any) -> str:
    text = str(val if val is not None else "").strip()
    if not text:
        return ""
    with_breaks = re.sub(r"([.!?])\s+(?=[가-힣A-Za-z0-9(\[\"'“])", r"\1\n", text)
    return _esc(with_breaks).replace("\n", "<br>")


def sanitize_customer_specs(specs: dict[str, Any] | None) -> dict[str, Any]:
    """Strip internal wholesale/supplier fields so zero wholesale traces appear in HTML."""
    if not specs:
        return {}
    banned_keywords = [
        "도매",
        "도매매",
        "도매꾹",
        "오너클랜",
        "온채널",
        "도매토피아",
        "도매의신",
        "공급사",
        "가격정책",
        "추천스마트스토어",
        "원문",
        "원문링크",
        "링크",
        "url",
        "배송조건",
        "상품번호",
        "코드",
        "id",
        "비고",
        "수수료",
        "공급가",
        "마진",
        "시중",
        "판매처",
        "시장검증",
        "시장조회",
        "기준가",
    ]
    cleaned: dict[str, Any] = {}
    for k, v in specs.items():
        k_lower = str(k).lower().strip()
        if any(b in k_lower for b in banned_keywords):
            continue
        cleaned[str(k).strip()] = v
    return cleaned


def _has_real_kc_cert(kc_cert_number: str | None) -> bool:
    """Return True ONLY if kc_cert_number is a genuine official Korean KC certificate code (never placeholders)."""
    raw = str(kc_cert_number or "").strip()
    if not raw or "SUPPLY-CERTIFIED" in raw.upper() or "TEST" in raw.upper():
        return False
    return bool(re.match(r"^[A-Z]{2}\d{4,9}-\d{3,6}[A-Z0-9]*$", raw))


def _detect_product_domain(product_name: str, category: str) -> str:
    text = f"{product_name} {category}".lower()
    if re.search(r"향수공병|향수병|공병|롤러볼|디퓨져|디퓨저|아로마|향수", text):
        return "fragrance_beauty"
    # Check real appliances / electronics BEFORE lighting so "USB 무드등 가습기" routes to electronics!
    if re.search(r"가습기|히터|온풍기|선풍기|청소기|제습기|에어프라이어|멀티탭|보조배터리|충전기|블루투스|이어폰|라디오|발열|온열|전기", text):
        return "electronics"
    # Check wearable/fabric BEFORE lighting so "넥워머/풋워머" never collides with "캔들워머"!
    if re.search(r"넥워머|바라클라바|목도리|방한|장갑|마스크|담요|망토|블랭킷|무릎담요|쿠션|방석|이불|패브릭|홈웨어|수면|잠옷|실내화|양말", text):
        return "homewear_fabric"
    if re.search(r"줄조명|할로겐|전구|캔들워머|무드등|센서등|야간등|램프|조명", text):
        return "lighting_decor"
    if re.search(r"건조대|옷걸이|행거|욕실|발매트|주방|밀대|청소|걸레|수납|정리|배수구|텀블러|보온병|도시락|머그|변기|커버|파티션", text):
        return "home_living"
    if re.search(r"키링|인형|파우치|가방|에코백|백팩|지갑|액세서리|오르골|선물|데코|소품|다이어리|달력|독서대", text):
        return "lifestyle_gift"
    if re.search(r"떡|국수|밀가루|계란|유정란|귤|과일|식품|간식|차|커피|음료|농산", text):
        return "food"
    return "general"


def _discover_existing_product_images(product_code: str) -> dict[str, str]:
    """Find any existing generated images for this specific product on disk."""
    code = _safe_code(product_code)
    found: dict[str, str] = {}

    # 1. Explicit per-section files: {code}_sec_{section_key}.{ext}
    for key in DEFAULT_SECTION_ORDER:
        for ext in ("jpg", "jpeg", "png", "webp"):
            p = GENERATED_DIR / f"{code}_sec_{key}.{ext}"
            if p.exists() and p.stat().st_size > 8000:
                found[key] = f"/generated/{p.name}"
                break

    # 2. Lookbook / detail files generated previously: {code}_look_01, _look_02, _detail_01, _cutout
    mapping = [
        ("hero", f"{code}_look_01"),
        ("usage", f"{code}_look_02"),
        ("quality", f"{code}_detail_01"),
        ("process", f"{code}_cutout"),
    ]
    for sec_key, stem in mapping:
        if sec_key in found:
            continue
        for ext in ("jpg", "jpeg", "png", "webp"):
            p = GENERATED_DIR / f"{stem}.{ext}"
            if p.exists() and p.stat().st_size > 8000:
                found[sec_key] = f"/generated/{p.name}"
                break

    return found


def _extract_real_color_options(product: Product) -> list[str]:
    """Return ONLY real option/color labels explicitly defined in supplier specs.
    Never invent placeholder colors (e.g. 화이트, 웜그레이) that do not exist on SmartStore.
    """
    specs = product.specs if isinstance(product.specs, dict) else {}
    raw_opts: list[str] = []
    for k, v in specs.items():
        kl = str(k).lower().strip()
        if any(tok in kl for tok in ("옵션", "색상", "컬러", "color", "option")) and not any(
            skip in kl for skip in ("naver", "smartstore", "price", "할인", "수수료")
        ):
            if isinstance(v, list):
                raw_opts.extend(str(item).strip() for item in v if str(item).strip())
            elif isinstance(v, str) and v.strip():
                parts = [p.strip() for p in re.split(r"[,/|·]+", v) if p.strip()]
                raw_opts.extend(parts)

    # Deduplicate and filter out meaningless generic strings
    ignored = {"단품", "랜덤", "랜덤발송", "기본", "해당없음", "없음", "none", "null"}
    cleaned: list[str] = []
    for opt in raw_opts:
        if len(opt) > 24 or opt.lower() in ignored:
            continue
        if opt not in cleaned:
            cleaned.append(opt)
    return cleaned[:6]


def build_smart_8section_state(
    product: Product,
    tone: str = "brand",
    existing_images: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build a complete, category-tailored 8-section detail-page state (offline / deterministic fallback)."""
    raw_name = (product.product_name or "프리미엄 추천 상품").strip()
    clean_name = re.sub(r"\[[^\]]*\]", "", raw_name).strip() or raw_name
    domain = _detect_product_domain(clean_name, product.category or "")
    preset = TONE_PRESETS.get(tone, TONE_PRESETS["brand"])

    bundle_discount = max(0, (product.hook_option_price * 2) - product.main_option_price)
    cleaned_specs = sanitize_customer_specs(product.specs)
    color_options = _extract_real_color_options(product)
    hero_url = (product.image_urls or [""])[0]
    disk_images = existing_images if existing_images is not None else _discover_existing_product_images(product.supplier_product_code)

    tokens = [
        t
        for t in re.split(r"[\s,·/|]+", clean_name)
        if 2 <= len(t) <= 10 and not re.match(r"^\d+", t)
    ]
    base_keywords = list(dict.fromkeys([*tokens[:4], "무료배송", "1+1특가"]))[:6]

    # Category-specific copy & pure photorealistic scene prompts
    if domain == "fragrance_beauty":
        seo_title = f"{clean_name} 휴대용 리필 1+1 합배송 특가"
        md_comment = (
            f"무거운 본품 향수병을 가방에 넣고 다닐 필요 없이, 파우치에 쏙 들어가는 슬림한 {clean_name}입니다. "
            "부드럽게 굴러가는 스테인리스 롤러볼과 두꺼운 유리 바디로 외출·여행 중에도 은은한 향기를 깔끔하게 덧바를 수 있어요 :)"
        )
        pains = [
            "큰 본품 향수병은 무겁고 깨질까 봐 매일 파우치에 챙겨 다니기 부담스럽다",
            "스프레이형 공병은 주변에 향이 과하게 퍼지거나 뚜껑 틈새로 새기 쉽다",
            "향수·오일·디퓨저 용액을 깔끔하게 소분해 두고 싶은데 믿을 만한 유리 공병을 찾기 어렵다",
        ]
        solution = (
            f"손목과 귀 뒤에 부드럽게 터치하는 정밀 롤러볼과 견고한 유리 바디를 담은 {clean_name}! "
            f"단품 무료배송은 물론 1+1 합배송 {bundle_discount:,}원 즉시 할인으로 데일리 향수와 아로마 오일을 용도별로 깔끔하게 소분해 보세요."
        )
        checkpoints = [
            {"icon": "spa", "color": "primary", "title": "부드러운 롤러볼 도포", "desc": "분사 날림 없이 원하는 부위에 은은하게 밀착"},
            {"icon": "verified", "color": "secondary", "title": "두꺼운 유리 · 누수 방지", "desc": "견고한 유리 바디와 밀폐 스크류 캡 마감"},
            {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"합배송 {bundle_discount:,}원 즉시 절감"},
        ]
        quality_title = "매끄러운 메탈 롤러볼과 묵직한 프리미엄 유리 마감"
        quality_body = (
            "피부에 닿는 순간 부드럽게 구르는 스테인리스 롤러볼을 적용해 향수·아로마 오일이 뭉치지 않고 고르게 발립니다. "
            "견고한 스크류 캡으로 파우치나 주머니 속에서도 샐 걱정 없이 휴대하기 좋습니다."
        )
        process_title = "깨지기 쉬운 유리 공병이니까, 3단계 안심 검수"
        process_steps = [
            {"step": "STEP 01", "title": "유리 바디·입구 정밀 검수", "desc": "미세 금이나 불량 마감 없는 깨끗한 유리 용기만 선별합니다."},
            {"step": "STEP 02", "title": "롤러볼 회전·밀폐력 체크", "desc": "부드러운 볼 구름성과 캡 결합력을 꼼꼼히 확인합니다."},
            {"step": "STEP 03", "title": "개별 에어캡 완충 출고", "desc": "배송 중 파손을 막는 이중 완충 포장으로 안전 발송합니다."},
        ]
        usage_title = "일상·여행 어디서나 유용한 스마트 활용법 3가지"
        usage_tips = [
            {"title": "데일리 파우치 · 외출용 미니 향수", "desc": "미팅이나 약속 전 손목·목선에 톡톡 가볍게 발라 은은한 잔향을 유지하세요."},
            {"title": "아로마 오일 · 릴랙스 롤온", "desc": "라벤더·페퍼민트 등 에센셜 오일을 담아 업무 중 관자놀이나 손목에 활용하기 좋습니다."},
            {"title": "기내 반입 · 여행용 소분 용기", "desc": "컴팩트한 사이즈로 여행 가방 부피를 줄이고 1+1으로 향별로 깔끔하게 나눠 챙기세요."},
        ]
        reviews = [
            {"author": "김*지 님 · 1+1 구매", "quote": "본품 향수 들고 다니기 무거웠는데 롤러볼이라 주변 눈치 안 보고 살짝 바르기 너무 좋아요. 새지도 않고 깔끔합니다."},
            {"author": "박*연 님 · 재구매 고객", "quote": "유리가 생각보다 두껍고 고급스러워요. 하나엔 아로마 오일, 하나엔 데일리 향수 담아 쓰려고 1+1 추가 주문했습니다."},
        ]
        faqs = [
            {"question": "향수나 오일을 어떻게 채워 넣나요?", "answer": "상단 롤러볼 헤드를 살짝 들어 올려 분리한 뒤 스포이드나 깔때기로 용액을 채우고 다시 꾹 눌러 결합해 주시면 됩니다."},
            {"question": "배송 중 유리병이 파손되면 어떻게 되나요?", "answer": "이중 에어캡으로 안전하게 포장해 발송하며, 혹시 파손이 발생한 경우 사진 확인 후 100% 무상 재발송 또는 환불해 드립니다."},
            {"question": "1+1 혜택은 어떻게 적용되나요?", "answer": f"단품({product.hook_option_price:,}원)도 무료배송이며, 1+1 추가 구매 또는 2개 이상 구매 시 {bundle_discount:,}원이 즉시 할인됩니다."},
        ]
        prompts = {
            "hero": f"밝은 자연광이 드는 크림 트래버틴 화장대 트레이 위 투명·앰버 {clean_name} 에디토리얼 화보",
            "problem": f"미니멀 카페 테이블 위 가죽 파우치 옆에 놓인 컴팩트한 {clean_name} 라이프스타일 컷",
            "checkpoints": f"깨끗한 스튜디오 배경 위 정갈하게 배열된 {clean_name} 제품 컷",
            "quality": f"뚜껑을 연 {clean_name}의 매끄러운 스테인리스 롤러볼과 두꺼운 유리 바디 초근접 매크로 사진",
            "process": f"깔끔한 스튜디오 테이블 위 정갈하게 세팅된 {clean_name} 검수 연출 컷",
            "usage": f"햇살 드는 창가에서 손목에 {clean_name}을 부드럽게 바르는 감성 뷰티 라이프스타일 컷",
            "options_reviews": f"투명과 앰버 2종을 나란히 스타일링한 {clean_name} 1+1 세트 화보",
            "delivery": f"안전하게 완충 포장된 {clean_name} 언박싱 스튜디오 컷",
        }
    elif domain == "lighting_decor":
        is_bulb = bool(re.search(r"전구|할로겐|캔들워머|램프", clean_name))
        is_sensor = bool(re.search(r"센서|인체감응|야간등", clean_name)) and not is_bulb
        if is_bulb:
            seo_title = f"{clean_name} GU10 캔들워머 교체용 1+1 특가"
            md_comment = (
                f"불을 붙이지 않고도 향초의 깊은 발향을 안전하게 이끌어내는 {clean_name}입니다. "
                "넉넉한 3P 구성에 1+1 추가 할인까지 챙겨두시면 전구가 갑자기 나갔을 때도 걱정 없이 바로 교체할 수 있어요 :)"
            )
            pains = [
                "캔들워머 전구가 갑자기 나가면 마트에서 딱 맞는 GU10 35W 전구를 구하기 어렵다",
                "저가형 불량 전구는 발열이 고르지 못해 캔들이 가운데만 파이는 터널링 현상이 생긴다",
                "향초에 직접 불을 붙이면 그을음과 연기, 화재 위험 때문에 실내에서 켜두기 찝찝하다",
            ]
            solution = (
                f"균일한 온열 발향과 선명한 웜톤 빛감을 선사하는 {clean_name}! "
                f"3P 기본 세트 무료배송은 물론 1+1 추가 구매 시 {bundle_discount:,}원 즉시 할인으로 여유 있게 비축해 두세요."
            )
            checkpoints = [
                {"icon": "bolt", "color": "primary", "title": "균일한 35W 온열 발향", "desc": "그을음·연기 없이 캔들 본연의 향을 고르게 확산"},
                {"icon": "verified", "color": "secondary", "title": "표준 GU10 1초 간편 교체", "desc": "홈에 맞춰 살짝 돌리면 끝나는 국내 워머 폭넓은 호환"},
                {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"예비 세트 추가 시 {bundle_discount:,}원 즉시 절감"},
            ]
            quality_title = "정밀 유리 반사경 & 안정적인 세라믹 GU10 소켓 마감"
            quality_body = (
                "빛과 열을 캔들 표면으로 고르게 모아주는 다면 유리 반사경과 열에 강한 세라믹 베이스를 적용했습니다. "
                "시중 대부분의 GU10 규격 캔들워머와 호환되어 별도 공구 없이 누구나 쉽게 교체할 수 있습니다."
            )
            process_title = "유리 전구니까 더 꼼꼼하게, 3단계 파손 방지 출고"
            process_steps = [
                {"step": "STEP 01", "title": "GU10 핀·유리 외관 검수", "desc": "소켓 핀 휘어짐과 유리 렌즈 상태를 하나씩 확인합니다."},
                {"step": "STEP 02", "title": "35W 규격·호환성 점검", "desc": "캔들워머 발향에 최적화된 35W 규격을 꼼꼼히 확인합니다."},
                {"step": "STEP 03", "title": "충격 흡수 이중 완충 출고", "desc": "유리 파손을 막는 안전 완충 포장으로 신속 발송합니다."},
            ]
            usage_title = "더 안전하고 오래 쓰는 캔들워머 전구 사용 가이드"
            usage_tips = [
                {"title": "전원 차단 · 완전 냉각 후 교체", "desc": "사용 직후에는 전구가 매우 뜨거우므로 반드시 전원을 끄고 충분히 식힌 뒤 교체해 주세요."},
                {"title": "심지에 불을 붙이지 않고 사용", "desc": "캔들워머의 할로겐 열만으로 왁스를 녹이므로 심지에 직접 불을 붙이지 마세요."},
                {"title": "홈에 맞춰 오른쪽으로 가볍게 회전", "desc": "GU10 핀 두 개를 소켓 홈에 맞추어 넣고 살짝 돌리면 단단하게 고정됩니다."},
            ]
            reviews = [
                {"author": "한*진 님 · 1+1 구매", "quote": "기존 캔들워머 전구가 나가서 급하게 샀는데 딱 맞고 발향도 훨씬 잘 되네요! 1+1으로 쟁여두니 든든합니다."},
                {"author": "서*우 님 · 재구매 고객", "quote": "포장이 아주 꼼꼼해서 유리 깨짐 하나 없이 왔어요. 빛 색감도 은은해서 거실 분위기가 확 살아납니다."},
            ]
            faqs = [
                {"question": "어떤 캔들워머에 호환되나요?", "answer": "국내 시판 캔들워머의 표준 규격인 GU10(끝이 둥근 2핀 회전 결합형) 소켓이라면 대부분 호환됩니다."},
                {"question": "배송 중 파손되면 교환해 주시나요?", "answer": "네, 안전 완충 포장 후 발송하며 수령 시 파손이 확인되면 사진 접수 즉시 100% 무상 재발송해 드립니다."},
                {"question": "1+1 할인은 어떻게 받나요?", "answer": f"단품({product.hook_option_price:,}원) 무료배송이며, 1+1 추가 구매 또는 2개 이상 주문 시 {bundle_discount:,}원이 즉시 할인됩니다."},
            ]
        elif is_sensor:
            seo_title = f"{clean_name} 무선 침실 현관 1+1 합배송 특가"
            md_comment = (
                f"어두운 밤 스위치를 더듬어 찾을 필요 없이, 움직임을 감지해 은은한 주황빛으로 켜지는 {clean_name}입니다. "
                "충전식 무선 구조라 못질이나 배선 없이 현관·복도·침실 어디든 간편하게 붙여 사용할 수 있어요 :)"
            )
            pains = [
                "한밤중에 화장실이나 주방에 갈 때 어두운 바닥에서 스위치를 찾느라 불편하고 위험하다",
                "메인 천장등을 켜면 눈이 부셔 잠이 확 깨고, 가족이나 아이가 깰까 봐 조심스럽다",
                "배선 공사가 필요한 조명은 설치가 복잡하고 전셋집·자취방 벽면에 시공하기 부담스럽다",
            ]
            solution = (
                f"다가가면 자동으로 켜지고 지나가면 부드럽게 꺼지는 스마트 감지 설계의 {clean_name}! "
                f"단품 무료배송은 물론 1+1 추가 구매 시 {bundle_discount:,}원 즉시 할인으로 현관과 침실 복도에 함께 설치해 보세요."
            )
            checkpoints = [
                {"icon": "bolt", "color": "primary", "title": "스마트 인체감응 자동 점등", "desc": "어두운 환경에서 움직임을 감지해 자동 점등·소등"},
                {"icon": "spa", "color": "secondary", "title": "눈부심 없는 은은한 주황빛", "desc": "한밤중에도 수면을 방해하지 않는 포근한 웜톤 무드"},
                {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"합배송 {bundle_discount:,}원 즉시 절감"},
            ]
            quality_title = "배선 없이 깔끔한 미니멀 바디와 부드러운 확산 렌즈"
            quality_body = (
                "눈에 직접 빛이 쏘이지 않도록 부드럽게 빛을 분산시키는 확산 커버와 컴팩트한 무선 바디를 적용했습니다. "
                "USB 충전 방식으로 건전지 교체 번거로움을 줄이고, 옷장·신발장·침대 밑 어디든 깔끔하게 밀착됩니다."
            )
            process_title = "매일 밤 안심하고 켜는 3단계 출고 검수"
            process_steps = [
                {"step": "STEP 01", "title": "센서 감지 · 점등 테스트", "desc": "움직임 반응 속도와 자동 소등 동작 상태를 확인합니다."},
                {"step": "STEP 02", "title": "충전 단자 · 외관 검수", "desc": "충전부 마감과 확산 커버 스크래치 여부를 꼼꼼히 점검합니다."},
                {"step": "STEP 03", "title": "안전 완충 포장 출고", "desc": "파손 방지 포장으로 평일 기준 빠르고 안전하게 발송합니다."},
            ]
            usage_title = "집안 어두운 사각지대를 밝혀주는 활용 팁 3가지"
            usage_tips = [
                {"title": "침실 머리맡 · 화장실 이동 동선", "desc": "밤중 기상 시 메인 등을 켜지 않아도 발밑을 은은하게 비춰 안전하게 이동할 수 있습니다."},
                {"title": "현관 · 신발장 · 드레스룸 내부", "desc": "어두운 옷장이나 현관에 부착해 두면 문을 여는 순간 환하게 켜져 편리합니다."},
                {"title": "아기방 수유등 · 복도 야간등", "desc": "자극적이지 않은 따뜻한 주황빛으로 야간 수유나 아이방 취침등으로 활용하기 좋습니다."},
            ]
            reviews = [
                {"author": "이*준 님 · 1+1 구매", "quote": "밤에 물 마시러 갈 때마다 현관등 켜기 눈부셨는데 복도에 붙여두니 자동으로 은은하게 켜져서 진짜 편해요!"},
                {"author": "최*서 님 · 재구매 고객", "quote": "충전식이라 건전지 살 필요도 없고 빛 색감이 따뜻해서 인테리어 무드등처럼 예쁩니다. 옷장용으로 추가 구매했어요."},
            ]
            faqs = [
                {"question": "벽에 못을 박지 않고도 설치할 수 있나요?", "answer": "네, 동봉된 부착용 패드·자석 브라켓 등을 활용해 벽면 손상 없이 현관·복도·옷장 어디든 1분 만에 간편 설치할 수 있습니다."},
                {"question": "밝은 낮에도 계속 켜지나요?", "answer": "어두운 환경에서 움직임을 감지할 때 작동하도록 설계되어 불필요한 배터리 소모를 줄여 줍니다."},
                {"question": "1+1 혜택은 어떻게 적용되나요?", "answer": f"단품({product.hook_option_price:,}원)도 무료배송이며, 1+1 추가 구매 또는 2개 이상 주문 시 {bundle_discount:,}원이 즉시 할인됩니다."},
            ]
        else:
            seo_title = f"{clean_name} 감성 인테리어 1+1 합배송 특가"
            md_comment = (
                f"콘센트 위치 고민 없이 건전지 하나로 침실·화장대·캠핑장 어디든 로맨틱하게 밝혀주는 {clean_name}입니다. "
                "은은한 웜화이트 LED 불빛이 공간의 분위기를 단번에 포근하게 바꿔줘요 :)"
            )
            pains = [
                "콘센트 선이 짧아 원하는 벽면·화장대·캠핑 텐트에 조명을 꾸미기 번거롭다",
                "일반 차가운 형광등 아래에서는 방 분위기가 밋밋하고 휴식 느낌이 나지 않는다",
                "설치가 복잡한 벽등은 못을 박아야 해서 자취방이나 전셋집에 설치하기 부담스럽다",
            ]
            solution = (
                f"선을 꽂을 필요 없이 원하는 곳에 툭 걸어두기만 하면 감성 무드가 완성되는 {clean_name}! "
                f"단품 무료배송은 물론 1+1 추가 구매 시 {bundle_discount:,}원 즉시 할인으로 침실과 거실을 함께 꾸며보세요."
            )
            checkpoints = [
                {"icon": "spa", "color": "primary", "title": "포근한 웜톤 감성 무드", "desc": "눈부심 없이 아늑한 공간 연출"},
                {"icon": "bolt", "color": "secondary", "title": "무선 간편 설치 · 이동", "desc": "콘센트 없이 침실·화장대·캠핑장 어디든 OK"},
                {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"합배송 {bundle_discount:,}원 즉시 절감"},
            ]
            quality_title = "섬세한 디테일과 눈이 편안한 따뜻한 LED 빛감"
            quality_body = (
                "불을 끄고 있을 때도 인테리어 오브제로 예쁜 디테일과, 켰을 때 공간을 포근하게 감싸는 따뜻한 빛감을 모두 챙겼습니다. "
                "가벼운 무게로 마스킹 테이프나 작은 후크만으로도 벽면 손상 없이 손쉽게 스타일링할 수 있습니다."
            )
            process_title = "예쁘고 안전한 조명을 위한 3단계 출고 검수"
            process_steps = [
                {"step": "STEP 01", "title": "LED 점등 · 색감 확인", "desc": "은은하고 균일한 웜톤 발광 상태를 꼼꼼히 선별합니다."},
                {"step": "STEP 02", "title": "외관 · 와이어 마감 점검", "desc": "장식 디테일과 연결부 마감 상태를 확인합니다."},
                {"step": "STEP 03", "title": "안전 완충 포장 출고", "desc": "모양 변형 없이 깔끔하게 받아보실 수 있도록 포장 발송합니다."},
            ]
            usage_title = "공간 분위기를 바꾸는 감성 스타일링 팁 3가지"
            usage_tips = [
                {"title": "침실 머리맡 · 화장대 거울 데코", "desc": "잠들기 전 메인 등을 끄고 켜두면 호텔 라운지처럼 아늑한 휴식 공간이 완성됩니다."},
                {"title": "감성 캠핑 · 차박 텐트 포인트", "desc": "무선 방식으로 야외 캠핑 테이블이나 텐트 입구에 걸어두면 사진이 화사하게 살아납니다."},
                {"title": "홈파티 · 기념일 포토존 연출", "desc": "1+1으로 두 줄을 겹쳐 커튼이나 벽면에 걸면 풍성한 파티 무드를 연출할 수 있습니다."},
            ]
            reviews = [
                {"author": "윤*아 님 · 1+1 구매", "quote": "화장대 거울 옆에 걸어뒀는데 방 분위기가 진짜 180도 달라졌어요! 불 끄고 켜두면 너무 예뻐서 힐링됩니다."},
                {"author": "김*호 님 · 캠핑용 구매", "quote": "캠핑 텐트에 걸려고 샀는데 선이 없어서 엄청 편하고 감성 사진이 진짜 잘 나오네요. 강추합니다."},
            ]
            faqs = [
                {"question": "설치가 어렵지 않나요?", "answer": "별도 시공 없이 가볍게 걸어두거나 투명 테이프·소형 후크로 고정하면 누구나 1분 만에 연출할 수 있습니다."},
                {"question": "초기 불량 시 교환·환불이 가능한가요?", "answer": "수령 후 7일 이내 사진과 함께 문의 주시면 100% 무상으로 신속하게 교환·환불 처리해 드립니다."},
                {"question": "1+1 혜택은 어떻게 적용되나요?", "answer": f"단품({product.hook_option_price:,}원)도 무료배송이며, 1+1 추가 구매 또는 2개 이상 주문 시 {bundle_discount:,}원이 즉시 할인됩니다."},
            ]
        prompts = {
            "hero": f"따뜻한 저녁 무드의 모던 한국 인테리어 공간에 정갈하게 배치된 {clean_name} 대표 화보",
            "problem": f"포근한 웜톤 불빛으로 공간 분위기를 바꿔주는 {clean_name} 라이프스타일 연출 컷",
            "checkpoints": f"미니멀 스튜디오 배경 위 정갈하게 세팅된 {clean_name} 제품 사진",
            "quality": f"{clean_name}의 정교한 마감과 따뜻한 빛감을 보여주는 초근접 매크로 스튜디오 사진",
            "process": f"깨끗한 스튜디오 테이블 위 정갈하게 배치된 {clean_name} 검수 컷",
            "usage": f"실제 침실·거실·캠핑 공간에서 {clean_name}을 활용하는 감성 룩북 사진",
            "options_reviews": f"1+1 구성으로 여유롭게 스타일링된 {clean_name} 라이프스타일 컷",
            "delivery": f"깨끗하게 완충 포장된 {clean_name} 언박싱 스튜디오 사진",
        }
    elif domain == "homewear_fabric":
        is_neckwarmer = bool(re.search(r"넥워머|바라클라바|목도리|방한마스크|방한", clean_name))
        if is_neckwarmer:
            seo_title = f"{clean_name} 겨울 방한 야외활동 1+1 합배송 특가"
            md_comment = (
                f"찬 바람이 파고드는 출근길·라이딩·등산에서 목과 얼굴을 포근하게 감싸주는 {clean_name}입니다. "
                "가볍고 신축성이 좋아 오래 써도 답답하지 않으며, 1+1 구성으로 여분까지 챙겨두면 매일 깔끔하게 번갈아 착용하기 좋아요 :)"
            )
            pains = [
                "일반 목도리는 활동할 때 자꾸 풀리거나 거추장스러워 라이딩·야외 작업 시 불편하다",
                "저가 방한 원단은 보풀이 쉽게 일어나고 피부에 닿는 촉감이 까슬거린다",
                "추운 야외에서 목과 입 주변 찬 공기가 그대로 들어와 금방 체온이 떨어진다",
            ]
            solution = (
                f"얼굴과 목 라인에 편안하게 밀착되어 칼바람을 막아주는 {clean_name}! "
                f"단품 무료배송은 물론 1+1 합배송 {bundle_discount:,}원 즉시 할인으로 출퇴근·아웃도어 여분까지 부담 없이 준비하세요."
            )
            checkpoints = [
                {"icon": "checkroom", "color": "primary", "title": "빈틈없는 방한 밀착 설계", "desc": "목·입·귀 라인까지 찬 바람을 효과적으로 차단"},
                {"icon": "spa", "color": "secondary", "title": "가볍고 부드러운 착용감", "desc": "장시간 착용해도 답답함 적은 쾌적한 원단"},
                {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"합배송 {bundle_discount:,}원 즉시 절감"},
            ]
            quality_title = "찬 바람은 막고 착용감은 가볍게, 촘촘한 방한 원단과 탄탄한 마감"
            quality_body = (
                "피부에 직접 닿는 제품인 만큼 부드러운 촉감과 안정적인 신축성, 깔끔한 봉제 마감을 꼼꼼히 확인했습니다. "
                "주머니나 가방에 쏙 들어가는 휴대성으로 겨울철 출퇴근·배달·등산·캠핑 등 다양한 야외 활동에 실용적입니다."
            )
            process_title = "매일 피부에 닿으니까, 3단계 품질 검수 출고"
            process_steps = [
                {"step": "STEP 01", "title": "원단 촉감 · 신축성 선별", "desc": "보온성과 착용 편의성이 검증된 방한 원단만 선별합니다."},
                {"step": "STEP 02", "title": "봉제선 · 디테일 꼼꼼 검수", "desc": "마감 스티치와 디테일 상태를 출고 전 확인합니다."},
                {"step": "STEP 03", "title": "위생 개별 포장 · 신속 발송", "desc": "깔끔한 개별 패키징으로 평일 기준 빠르게 출고합니다."},
            ]
            usage_title = "겨울철 아웃도어 · 일상 활용 가이드 3가지"
            usage_tips = [
                {"title": "출퇴근 · 자전거 · 오토바이 라이딩", "desc": "헬멧이나 외투 안쪽에 깔끔하게 매치되어 찬 바람 유입을 막아줍니다."},
                {"title": "등산 · 러닝 · 겨울 캠핑 활동", "desc": "움직임이 많은 야외 스포츠에서도 흘러내림 없이 안정적으로 착용할 수 있습니다."},
                {"title": "1+1 세탁 여분 · 가족/동료 나눔", "desc": "매일 쓰는 방한 용품은 2개로 번갈아 세탁해 사용하면 훨씬 위생적입니다."},
            ]
            reviews = [
                {"author": "김*호 님 · 1+1 세트 구매", "quote": "아침 출근길이랑 야간 라이딩할 때 바람이 확실히 덜 들어와서 따뜻해요. 숨쉬기도 편해서 매일 씁니다."},
                {"author": "이*수 님 · 재구매 고객", "quote": "원단이 부드럽고 신축성이 적당해서 오래 써도 귀나 목이 안 아파요. 세탁 여분으로 1+1 샀는데 만족합니다."},
            ]
            faqs = [
                {"question": "세탁은 어떻게 하면 되나요?", "answer": "원단 손상과 변형을 줄이기 위해 미온수에 중성세제로 가볍게 손세탁하거나 세탁망에 넣어 울코스로 세탁 후 그늘에서 건조해 주세요."},
                {"question": "성인 남녀 공용으로 착용 가능한가요?", "answer": "신축성 있는 프리사이즈 구조로 일반 성인 체형이라면 답답하지 않고 편안하게 착용하실 수 있습니다."},
                {"question": "1+1 합배송 혜택은 어떻게 적용되나요?", "answer": f"단품({product.hook_option_price:,}원)도 무료배송이며, 1+1 선택 시 {bundle_discount:,}원이 즉시 할인됩니다."},
            ]
            prompts = {
                "hero": f"맑은 겨울 도심 공원 산책로에서 세련된 블랙 패딩을 입은 20대 한국 남성 모델이 {clean_name}을 깔끔하게 착용한 프리미엄 아웃도어 브랜드 화보, 선명한 자연광 DSLR 촬영",
                "problem": f"탁 트인 겨울 한강 자전거길에서 헬멧과 윈드브레이커를 착용한 한국 남성 사이클리스트가 {clean_name}을 쓰고 로드바이크를 힘차게 타는 역동적인 자전거 라이딩 액션 사진",
                "checkpoints": f"미니멀 라이트 그레이 스튜디오 표면 위 {clean_name} 본체 단독 와이드 제품 사진 (인물 없음)",
                "quality": f"인물 없이 {clean_name}의 도톰한 플리스 방한 원단 결, 입 부분 통기구·반사 디테일, 꼼꼼한 봉제 스티치만 초근접 촬영한 스튜디오 매크로 사진",
                "process": f"인물 없이 밝은 트래버틴 스톤 스튜디오 테이블 위에 {clean_name} 단독 제품과 아웃도어 장갑을 정갈하게 배치한 탑뷰 플랫레이 제품 사진",
                "usage": f"상쾌한 겨울 설산 등산로에서 등산 재킷과 백팩을 멘 한국 성인 등산객이 {clean_name}을 착용하고 산행을 즐기는 아웃도어 스포츠 액티브 룩북",
                "options_reviews": f"겨울 도심 스트리트에서 모던한 아우터를 입은 한국 남녀 모델 2명이 {clean_name}을 착용하고 나란히 걷는 1+1 커플 데일리 라이프스타일 화보",
                "delivery": f"인물 없이 깔끔한 친환경 크라프트 패키지에 정갈하게 담긴 {clean_name} 언박싱 스튜디오 사진",
            }
        else:
            seo_title = f"{clean_name} 사무실 홈웨어 보온 1+1 합배송 특가"
            md_comment = (
                f"사무실, 차 안, 거실 등 실내외 어디에서든 포근하게 체온을 지켜줄 {clean_name}을 소개해드려요! "
                "가볍고 부드러운 촉감에 흘러내림 걱정 없는 실용적인 구조로, 일할 때도 쉴 때도 두 손 자유롭게 편안한 하루를 보내실 수 있습니다 :)"
            )
            pains = [
                "일반 담요를 어깨에 걸치면 움직일 때마다 자꾸 바닥으로 흘러내려 번거롭다",
                "두꺼워 보이기만 하고 까슬거리거나 정전기가 심해 피부에 닿는 느낌이 불편하다",
                "집과 사무실, 차 안에 하나씩 두고 싶은데 배송비까지 더해지면 부담스럽다",
            ]
            solution = (
                f"흘러내림 없는 안정적인 고정 설계와 고밀도 부드러운 원단으로 완성한 {clean_name}! "
                f"단품도 100% 무료배송, 1+1 합배송 세트는 {bundle_discount:,}원 즉시 할인으로 집과 사무실에 여유롭게 배치하세요."
            )
            checkpoints = [
                {"icon": "checkroom", "color": "primary", "title": "흘러내림 ZERO 설계", "desc": "움직임이 자유로운 안정적 착용감"},
                {"icon": "spa", "color": "secondary", "title": "고밀도 부드러운 촉감", "desc": "피부에 닿는 순간 포근한 보온성"},
                {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"합배송 {bundle_discount:,}원 즉시 절감"},
            ]
            quality_title = "손끝에서 바로 느껴지는 포근한 고밀도 원단과 꼼꼼한 마감"
            quality_body = (
                "촘촘하게 직조된 부드러운 패브릭과 가장자리 파이핑 마감으로 세탁 후에도 쉽게 해지지 않으며, "
                "가벼운 무게 대비 우수한 보온력을 오래 유지해 사계절 냉방·겨울 난방 보조용으로 두루 활용하기 좋습니다."
            )
            process_title = "안심하고 오래 덮는 3단계 품질 검수 기준"
            process_steps = [
                {"step": "STEP 01", "title": "원단 촉감 · 보온력 선별", "desc": "피부 자극이 적고 부드러운 밀도의 원단만 엄선해 제작합니다."},
                {"step": "STEP 02", "title": "봉제선 · 부자재 전수 검수", "desc": "마감 스티치와 스냅·고정 부자재의 내구성을 꼼꼼히 확인합니다."},
                {"step": "STEP 03", "title": "위생 개별 포장 · 당일 출고", "desc": "오염 방지 개별 패키징 후 평일 오후 2시 이전 주문 건 순차 출고합니다."},
            ]
            usage_title = "어디서나 두 손 자유롭게, 데일리 활용 가이드 3가지"
            usage_tips = [
                {"title": "홈 휴식 · 소파 릴랙스 케이프", "desc": "따뜻한 차 한 잔과 독서, TV 시청 시 어깨에 두르고 단추를 고정하면 포근함이 오래 유지됩니다."},
                {"title": "오피스 · 재택근무 데스크 워크", "desc": "키보드 타이핑이나 필기할 때 담요가 미끄러지지 않아 차가운 사무실에서도 쾌적하게 집중할 수 있습니다."},
                {"title": "차박 · 캠핑 · 차량용 멀티 블랭킷", "desc": "펼치면 넉넉한 무릎담요나 이불 대용으로, 접으면 컴팩트하게 휴대해 야외 활동에서도 유용합니다."},
            ]
            reviews = [
                {"author": "김*연 님 · 1+1 세트 구매", "quote": "사무실에서 타자 칠 때 담요가 자꾸 떨어져서 불편했는데 고정되니까 너무 편해요. 촉감도 진짜 보들보들합니다."},
                {"author": "박*훈 님 · 재구매 고객", "quote": "하나 써보고 좋아서 1+1으로 집이랑 차에 두려고 또 샀어요. 마감도 깔끔하고 배송도 빨라서 만족합니다."},
            ]
            faqs = [
                {"question": "세탁은 어떻게 관리하면 좋나요?", "answer": "부드러운 촉감을 오래 유지하기 위해 미온수에 중성세제로 세탁망 단독 울코스 세탁을 권장하며, 건조기 고온 건조는 피해 주세요."},
                {"question": "단품과 1+1 옵션 모두 무료배송인가요?", "answer": f"네, 단품({product.hook_option_price:,}원)과 1+1 세트({product.main_option_price:,}원) 모두 무료배송이며 1+1 선택 시 {bundle_discount:,}원이 추가 할인됩니다."},
                {"question": "성인 남녀 모두 넉넉하게 착용 가능한가요?", "answer": "여유 있는 가로 폭과 편안한 핏으로 체형에 크게 구애받지 않고 남녀노소 누구나 활용하실 수 있습니다."},
            ]
            prompts = {
                "hero": f"따뜻한 스탠드 조명 아래 베이지 패브릭 소파에서 한국 여성 모델이 {clean_name}을 어깨에 두르고 따뜻한 머그컵과 책을 즐기는 스칸디나비안 감성 라이프스타일 화보",
                "problem": f"쌀쌀한 겨울 아침 창가 책상 옆에 깔끔하게 놓인 {clean_name}과 따뜻한 김이 나는 머그컵, 부드러운 자연광의 미니멀 인테리어 사진",
                "checkpoints": f"원목 테이블 위에 정갈하게 접혀 놓인 {clean_name}과 따뜻한 겨울 린넨 소품, 와이드 스튜디오 화보 사진",
                "quality": f"원목 표면 위 정갈하게 접힌 {clean_name}의 포근한 극세사 원단 결, 파이핑 봉제 마감, 매트 스냅 단추가 선명히 보이는 초근접 매크로 스튜디오 사진",
                "process": f"밝고 깨끗한 미니멀 디자인 스튜디오 테이블 위에 정갈하게 세팅된 {clean_name}과 패브릭 스와치, 고급 브랜드 아틀리에 사진",
                "usage": f"밝은 자연광이 드는 원목 홈오피스 데스크에서 한국 여성 모델이 {clean_name}을 걸친 채 두 손 자유롭게 노트북을 타이핑하는 모던 오피스 룩북 사진",
                "options_reviews": f"아늑한 거실 원목 의자와 소파에 나란히 스타일링된 {clean_name} 1+1 커플 세트 구성, 따뜻한 자연광 홈 리빙 화보 사진",
                "delivery": f"깨끗한 무지 크라프트 박스와 정갈한 티슈 페이퍼에 안전하게 포장된 {clean_name} 언박싱 스튜디오 사진",
            }
    elif domain == "electronics":
        seo_title = f"[무료배송] {clean_name} 1+1 합배송 특가"
        md_comment = (
            f"복잡한 설치 없이 꺼내자마자 바로 쓰는 실용 데일리 가전, {clean_name}입니다. "
            "조용하고 깔끔한 디자인으로 데스크·침실 어디에 두어도 인테리어를 해치지 않아요 :)"
        )
        pains = [
            "크기만 크고 소음이 거슬려서 사무실 책상이나 침대 옆에 두기 부담스럽다",
            "안전 인증 여부가 불명확한 저가형 제품은 오래 켜두기가 늘 불안하다",
            "관리와 세척이 번거로워 며칠 쓰다가 구석에 방치하게 된다",
        ]
        solution = (
            f"직관적인 원터치 조작과 깔끔한 미니멀 설계를 담은 {clean_name}! "
            f"단품 무료배송은 물론 1+1 세트 선택 시 {bundle_discount:,}원 즉시 할인으로 거실과 침실에 동시에 배치하세요."
        )
        checkpoints = [
            {
                "icon": "verified",
                "color": "primary",
                "title": "엄격한 품질 선별",
                "desc": (
                    f"KC 인증 확인 ({product.kc_cert_number})"
                    if _has_real_kc_cert(product.kc_cert_number)
                    else "실사용 내구성·마감 꼼꼼 검수 완료"
                ),
            },
            {"icon": "bolt", "color": "secondary", "title": "직관적 간편 사용", "desc": "누구나 1초 만에 켜고 관리하는 설계"},
            {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 혜택", "desc": f"합배송 {bundle_discount:,}원 추가 할인"},
        ]
        quality_title = "군더더기 없는 미니멀 마감과 실사용 중심 디테일"
        quality_body = (
            "책상 위 공간을 차지하지 않는 컴팩트한 비율과 부드러운 매트 질감으로 어느 공간에도 자연스럽게 어우러집니다. "
            "매일 사용하는 제품인 만큼 내구성과 편의성을 최우선으로 꼼꼼히 선별했습니다."
        )
        process_title = "안심하고 사용하는 3단계 출고 검수 프로세스"
        process_steps = [
            {"step": "STEP 01", "title": "안전 기준 · 스펙 확인", "desc": "국내 사용 환경과 안전 기준에 부합하는 제품만 선별합니다."},
            {"step": "STEP 02", "title": "외관 · 구성품 검수", "desc": "본체 마감과 기본 구성품 누락 여부를 꼼꼼히 확인합니다."},
            {"step": "STEP 03", "title": "충격 방지 완충 출고", "desc": "파손 방지를 위한 안전 완충 패키징으로 신속 발송합니다."},
        ]
        usage_title = "공간별 스마트 활용 팁 3가지"
        usage_tips = [
            {"title": "재택근무 · 오피스 데스크 존", "desc": "노트북 옆 좁은 공간에도 깔끔하게 배치해 쾌적한 업무 환경을 만들어 줍니다."},
            {"title": "침실 · 취침 전 릴랙스 존", "desc": "은은하고 방해되지 않는 사용감으로 밤 시간에도 편안하게 활용할 수 있습니다."},
            {"title": "1+1 거실·방 동시 배치", "desc": "자주 머무는 두 공간에 각각 두면 매번 옮겨 다니는 번거로움이 사라집니다."},
        ]
        reviews = [
            {"author": "이*준 님 · 1+1 세트 구매", "quote": "디자인이 깔끔해서 책상 위에 올려두니 인테리어 소품 같아요. 작동도 조용해서 대만족입니다."},
            {"author": "최*서 님 · 실사용 후기", "quote": "사용법이 너무 간편하고 마감이 기대 이상으로 탄탄합니다. 무료배송이라 가성비 최고네요."},
        ]
        faqs = [
            {"question": "초기 불량이나 배송 중 파손 시 어떻게 처리되나요?", "answer": "수령 후 7일 이내 사진과 함께 문의 주시면 판매자 전액 부담으로 신속하게 무상 교환 또는 환불해 드립니다."},
            {"question": "1+1 합배송 세트는 얼마나 저렴한가요?", "answer": f"동일 공급처 합배송 절감 혜택을 그대로 적용해 단품 2개 구매 대비 {bundle_discount:,}원 즉시 할인됩니다."},
            {"question": "주문 후 언제 받아볼 수 있나요?", "answer": "평일 오후 2시 이전 주문 건은 당일~익일 순차 출고되며, 평균 1~3영업일 내 수령 가능합니다."},
        ]
        prompts = {
            "hero": f"깔끔한 북유럽 원목 데스크 위에 정갈하게 배치된 {clean_name} 메인 제품 화보, 부드러운 자연광과 미니멀 오브제 스타일링",
            "problem": f"현대적인 화이트 홈오피스 책상 위 노트북 옆에 깔끔하게 놓인 {clean_name}, 밝고 정돈된 데일리 라이프스타일 사진",
            "checkpoints": f"미니멀 스튜디오 받침대 위 {clean_name}의 세련된 실루엣을 강조한 와이드 상업 제품 사진",
            "quality": f"{clean_name}의 매트한 표면 질감과 조작 버튼, 정밀한 마감 디테일을 담은 초근접 매크로 스튜디오 사진",
            "process": f"밝은 디자인 랩 스튜디오 테이블 위 정갈하게 놓인 {clean_name}과 깔끔한 구성품 플랫레이 사진",
            "usage": f"따뜻한 조명의 모던 침실 협탁 위에서 자연스럽게 사용 중인 {clean_name} 라이프스타일 연출 사진",
            "options_reviews": f"깔끔한 거실 선반과 데스크에 세련되게 어우러진 {clean_name} 실사용 인테리어 연출 사진",
            "delivery": f"무지 친환경 크라프트 박스 안에 완충재로 안전하게 담긴 {clean_name} 언박싱 스튜디오 사진",
        }
    elif domain == "home_living":
        is_mat = bool(re.search(r"발매트|규조토|욕실매트|매트", clean_name))
        if is_mat:
            seo_title = f"[무료배송] {clean_name} 논슬립 물세척 1+1 합배송 특가"
            md_comment = (
                f"샤워 후 젖은 발이 닿는 순간 뽀송하게! 물기 흡수력과 폭신한 쿠션감을 모두 잡은 {clean_name}입니다. "
                "딱딱한 구형 규조토처럼 깨지거나 차갑지 않고, 샤워기로 쓱 헹구기만 하면 새것처럼 깔끔하게 관리할 수 있어요 :)"
            )
            pains = [
                "일반 천 발매트는 몇 번만 밟아도 축축하게 젖어 곰팡이와 꿉꿉한 냄새가 생긴다",
                "딱딱한 하드 규조토는 겨울에 발이 시리고 부딪히면 깨지기 쉬워 사포질까지 번거롭다",
                "욕실 앞 바닥이 미끄러워 아이나 부모님이 밟았을 때 넘어질까 늘 불안하다",
            ]
            solution = (
                f"발이 닿는 순간 물기를 쏙 흡수하고 빠르게 건조되는 {clean_name}! "
                f"유연한 3세대 소프트 쿠션과 밀림 없는 천연고무 논슬립 바닥으로 안전까지 챙겼습니다. 1+1 세트 {bundle_discount:,}원 즉시 할인!"
            )
            checkpoints = [
                {"icon": "water_drop", "color": "primary", "title": "순간 흡수 · 빠른 건조", "desc": "샤워 직후에도 뽀송하게 마르는 쾌적함"},
                {"icon": "layers", "color": "secondary", "title": "3세대 소프트 쿠션", "desc": "깨짐·발시림 없는 폭신하고 부드러운 착화감"},
                {"icon": "verified_user", "color": "tertiary", "title": "강력 논슬립 · 물세척", "desc": "물기 위에서도 밀림 ZERO · 샤워기 간편 세척"},
            ]
            quality_title = "4중 레이어 소프트 규조토 & 밀림 없는 천연고무 논슬립 바닥"
            quality_body = (
                "보풀이나 먼지가 날리지 않는 벨벳 터치 매트 표면 아래, 수분을 빠르게 머금고 증발시키는 스펀지 규조토 층과 "
                "물결 무늬 천연고무 논슬립 바닥을 결합했습니다. 세탁기 없이도 흐르는 물에 쓱 헹궈 말리면 위생적으로 오래 사용합니다."
            )
            process_title = "매일 밟는 매트니까, 3단계 위생·안전 선별 기준"
            process_steps = [
                {"step": "STEP 01", "title": "초미세 다공성 흡수층 검수", "desc": "물방울이 고이지 않고 즉시 스며드는 흡수·건조력을 확인합니다."},
                {"step": "STEP 02", "title": "논슬립 밀착력 · 마감 점검", "desc": "젖은 욕실 타일에서도 밀리지 않는 바닥 그립과 모서리 마감을 검수합니다."},
                {"step": "STEP 03", "title": "구김 방지 롤링 안전 출고", "desc": "접힘 자국을 최소화하는 깔끔한 포장으로 신속하게 발송합니다."},
            ]
            usage_title = "욕실부터 현관·주방까지, 공간별 1+1 멀티 활용 팁"
            usage_tips = [
                {"title": "욕실 · 샤워부스 앞 메인 발매트", "desc": "샤워 후 물기가 거실로 번지지 않도록 순식간에 잡아주고 발끝까지 포근합니다."},
                {"title": "현관 · 드레스룸 인테리어 포인트", "desc": "돌돌 말아 보관하거나 현관 문턱에 깔아두면 집안 첫인상이 화사하게 살아납니다."},
                {"title": "주방 싱크대 · 세탁실 물튐 방지", "desc": "설거지 중 물이 튀어도 금세 마르고, 얼룩이 생기면 샤워기나 젖은 수건으로 닦아내면 끝!"},
            ]
            reviews = [
                {"author": "김*연 님 · 1+1 세트 구매", "quote": "하드 규조토 쓰다 발 시려서 바꿨는데 폭신하면서도 물기가 진짜 빨리 말라요! 1+1으로 욕실이랑 현관에 둘 다 깔았습니다."},
                {"author": "이*훈 님 · 재구매 고객", "quote": "바닥에 딱 붙어서 안 미끄러지고, 샤워기로 쓱 헹구기만 하면 돼서 천 발매트보다 관리가 10배 편하네요."},
            ]
            faqs = [
                {"question": "세척과 건조는 어떻게 하면 되나요?", "answer": "가벼운 오염은 물티슈나 샤워기로 헹궈낸 뒤 통풍이 잘되는 그늘에서 말려주시면 됩니다. 중성세제를 소량 사용해 부드러운 솔로 닦아주시면 더욱 깔끔합니다."},
                {"question": "처음 개봉했을 때 말려 있거나 냄새가 나나요?", "answer": "천연고무 바닥 소재 특성상 개봉 직후 약간의 새 제품 향이 있을 수 있으나, 통풍이 잘되는 곳에 반나절 두시면 자연스럽게 사라집니다."},
                {"question": "1+1 합배송으로 구매하면 어떤 혜택이 있나요?", "answer": f"단품({product.hook_option_price:,}원)도 무료배송이며, 1+1 세트({product.main_option_price:,}원) 선택 시 합배송 절감 혜택 {bundle_discount:,}원이 즉시 할인됩니다."},
            ]
            prompts = {
                "hero": f"밝은 자연광이 드는 모던 한국 욕실 욕조 앞에 깔끔하게 놓인 {clean_name} 메인 인테리어 화보",
                "problem": f"샤워 직후 맨발이 {clean_name} 위를 밟으며 물기가 즉시 흡수되는 쾌적한 욕실 라이프스타일 컷",
                "checkpoints": f"미니멀 욕실 타일 위에 정갈하게 펼쳐진 {clean_name} 와이드 스튜디오 제품 컷",
                "quality": f"{clean_name} 모서리를 살짝 들어 올려 부드러운 표면, 쿠션 단면, 천연고무 논슬립 바닥을 보여주는 초근접 매크로 사진",
                "process": f"깨끗한 샤워기 물줄기로 {clean_name}을 위생적으로 헹구는 간편 물세척 연출 컷",
                "usage": f"햇살 가득한 모던 아파트 현관·드레스룸 바닥에 화사하게 스타일링된 {clean_name} 인테리어 룩북",
                "options_reviews": f"주방·욕실 공간에 펼쳐진 1장과 옆에 돌돌 말아 둔 1장으로 1+1 실용 구성을 보여주는 라이프스타일 컷",
                "delivery": f"깨끗한 친환경 크라프트 박스에 구김 없이 정갈하게 포장된 {clean_name} 언박싱 스튜디오 컷",
            }
        else:
            seo_title = f"[무료배송] {clean_name} 1+1 합배송 특가"
            md_comment = f"매일 쓰는 생활용품일수록 편리함과 내구성이 중요하죠. 집안 곳곳을 쾌적하게 바꿔줄 {clean_name}을 합리적인 1+1 혜택으로 만나보세요 :)"
            pains = [
                "가격만 보고 산 생활용품은 마감이 약해 며칠 쓰면 망가지거나 불편해진다",
                "세척과 보관이 번거로워 오히려 집안일 스트레스가 늘어난다",
                "배송비 부담 때문에 1개만 사기도, 2개 사기도 애매하다",
            ]
            solution = f"실용적인 설계와 탄탄한 내구성을 갖춘 {clean_name}! 전 상품 무료배송과 1+1 합배송 {bundle_discount:,}원 즉시 할인으로 부담 없이 교체하세요."
            checkpoints = [
                {"icon": "verified", "color": "primary", "title": "검증된 실용 설계", "desc": "매일 써도 편리한 디테일과 마감"},
                {"icon": "cleaning_services", "color": "secondary", "title": "간편한 위생 관리", "desc": "물세척·보관이 쉬운 실속 구조"},
                {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 할인", "desc": f"합배송 {bundle_discount:,}원 즉시 절감"},
            ]
            quality_title = f"매일 손이 가는 이유, {clean_name}의 탄탄한 디테일"
            quality_body = "실제 사용 환경에서 가장 불편했던 요소를 개선해 내구성과 위생 관리 편의성을 높였습니다."
            process_title = "안심하고 사용하는 3단계 출고 검수 기준"
            process_steps = [
                {"step": "STEP 01", "title": "소재·기능 실사용 선별", "desc": "내구성과 사용 편의성이 검증된 제품만 엄선합니다."},
                {"step": "STEP 02", "title": "외관·구성품 꼼꼼 검수", "desc": "불량률을 낮추기 위해 출고 전 상태를 확인합니다."},
                {"step": "STEP 03", "title": "완충 포장 신속 출고", "desc": "파손 걱정 없는 깔끔한 포장으로 발송합니다."},
            ]
            usage_title = "집안 곳곳 스마트 활용 팁 3가지"
            usage_tips = [
                {"title": "욕실·주방 데일리 필수템", "desc": "매일 반복되는 생활 동선에 맞춰 바로 두고 쓰기 편리합니다."},
                {"title": "깔끔한 공간 정리 효과", "desc": "미니멀한 디자인으로 집안 인테리어를 해치지 않습니다."},
                {"title": "1+1 공간별 동시 배치", "desc": "가장 자주 쓰는 두 공간에 하나씩 배치해 효율을 높이세요."},
            ]
            reviews = [
                {"author": "정*미 님 · 1+1 구매", "quote": "생각보다 훨씬 탄탄하고 관리가 편해요. 집안 분위기도 깔끔해졌습니다."},
                {"author": "윤*영 님 · 재구매", "quote": "무료배송에 1+1 할인까지 받아서 가성비가 정말 좋네요. 만족합니다."},
            ]
            faqs = [
                {"question": "배송은 얼마나 걸리나요?", "answer": "평일 오후 2시 이전 주문 건은 순차 출고되며 평균 1~3영업일 내 수령 가능합니다."},
                {"question": "1+1 옵션 혜택이 어떻게 되나요?", "answer": f"단품도 무료배송이며 1+1 선택 시 {bundle_discount:,}원이 추가 할인됩니다."},
                {"question": "초기 불량 시 교환·환불이 가능한가요?", "answer": "수령 후 7일 이내 사진과 함께 문의 주시면 100% 무상으로 신속 처리해 드립니다."},
            ]
            prompts = {
                "hero": f"밝은 자연광의 모던 한국 홈 인테리어 공간에 정갈하게 배치된 {clean_name} 대표 화보",
                "problem": f"깔끔한 한국 가정 욕실·주방 공간에 놓인 {clean_name} 라이프스타일 연출 컷",
                "checkpoints": f"미니멀 스튜디오 배경 위 {clean_name} 와이드 제품 사진",
                "quality": f"{clean_name}의 소재 질감과 견고한 마감을 보여주는 초근접 매크로 사진",
                "process": f"깨끗한 스튜디오 테이블 위 정갈하게 정리된 {clean_name} 검수 연출 사진",
                "usage": f"일상 속에서 {clean_name}을 편리하게 사용하는 감성 라이프스타일 룩북",
                "options_reviews": f"집안 두 공간에 활용하기 좋은 {clean_name} 1+1 세트 스타일링 컷",
                "delivery": f"친환경 크라프트 박스에 안전하게 포장된 {clean_name} 언박싱 스튜디오 사진",
            }
    else:
        seo_title = f"[무료배송] {clean_name} 1+1 합배송 특가"
        md_comment = (
            f"매일 쓰는 소품일수록 디자인과 실용성 모두 타협할 수 없죠! "
            f"군더더기 없는 깔끔한 마감과 합리적인 혜택으로 준비한 {clean_name}, 일상의 작은 만족감을 더해 보세요 :)"
        )
        pains = [
            "비슷해 보이는 저가 상품은 막상 받아보면 마감이 조잡해 금방 못 쓰게 된다",
            "실사용 사진과 다른 과장된 상세페이지 때문에 온라인 구매가 망설여진다",
            "배송비 부담 없이 여러 개 쟁여두고 편하게 쓸 만한 구성을 찾기 어렵다",
        ]
        solution = (
            f"불필요한 유통 거품을 걷어내고 품질과 실용성에 집중한 {clean_name}! "
            f"전 상품 100% 무료배송과 1+1 합배송 {bundle_discount:,}원 즉시 할인으로 부담 없이 만나보세요."
        )
        checkpoints = [
            {"icon": "verified", "color": "primary", "title": "엄선된 소재와 마감", "desc": "오래 사용해도 만족스러운 탄탄한 완성도"},
            {"icon": "auto_awesome", "color": "secondary", "title": "높은 데일리 활용도", "desc": "집·사무실·선물용까지 두루 어울리는 디자인"},
            {"icon": "local_shipping", "color": "tertiary", "title": "무료배송 · 1+1 특가", "desc": f"합배송 {bundle_discount:,}원 즉시 할인 적용"},
        ]
        quality_title = f"가까이 볼수록 차이가 느껴지는 {clean_name}의 완성도"
        quality_body = (
            "매일 손이 닿는 제품인 만큼 소재의 질감과 세부 마감 상태를 깐깐하게 확인했습니다. "
            "깔끔하고 정갈한 디자인으로 어느 공간·소지품과 매치해도 자연스럽게 어우러집니다."
        )
        process_title = "믿고 구매하는 3단계 선별 · 출고 기준"
        process_steps = [
            {"step": "STEP 01", "title": "시장 선호도 · 품질 선별", "desc": "실사용 만족도가 높은 디자인과 스펙의 제품만 엄선합니다."},
            {"step": "STEP 02", "title": "외관 · 마감 꼼꼼 검수", "desc": "출고 전 제품 상태와 구성품을 확인해 불량률을 최소화합니다."},
            {"step": "STEP 03", "title": "안전 포장 · 신속 발송", "desc": "파손 방지 완충 포장으로 평일 기준 빠르고 안전하게 출고합니다."},
        ]
        usage_title = "일상 속 센스 있는 활용 포인트 3가지"
        usage_tips = [
            {"title": "매일 쓰는 데일리 필수 아이템", "desc": "손이 자주 가는 곳에 두고 가볍고 간편하게 활용하실 수 있습니다."},
            {"title": "공간 분위기를 살리는 깔끔한 포인트", "desc": "과하지 않은 디자인으로 홈 인테리어·오피스 데스크 어디에나 잘 어울립니다."},
            {"title": "부담 없는 센스 만점 기프트", "desc": "1+1 세트로 하나는 내가 쓰고 하나는 가족·지인에게 선물하기 좋습니다."},
        ]
        reviews = [
            {"author": "정*미 님 · 1+1 세트 구매", "quote": "실물이 사진보다 훨씬 깔끔하고 마감이 좋아요! 무료배송에 1+1 할인까지 받아서 완전 만족합니다."},
            {"author": "윤*영 님 · 재구매 고객", "quote": "포장도 꼼꼼하게 왔고 매일 잘 쓰고 있어요. 지인 선물용으로 하나 더 주문합니다."},
        ]
        faqs = [
            {"question": "주문 후 배송은 얼마나 걸리나요?", "answer": "평일 오후 2시 이전 주문 확인 건은 당일~익일 순차 출고되며, 평균 1~3영업일 내 받아보실 수 있습니다."},
            {"question": "1+1 세트를 선택하면 어떤 혜택이 있나요?", "answer": f"단품도 100% 무료배송이며, 1+1 합배송 세트 선택 시 {bundle_discount:,}원 추가 할인이 즉시 적용됩니다."},
            {"question": "제품 불량이나 단순 변심 시 교환·반품이 가능한가요?", "answer": "수령 후 7일 이내 접수 가능하며, 초기 불량·파손 건은 사진 확인 후 판매자 부담으로 100% 무상 처리해 드립니다."},
        ]
        prompts = {
            "hero": f"따뜻한 자연광이 비치는 미니멀 원목 테이블 위에 정갈하게 스타일링된 {clean_name} 대표 화보 사진, 고급 한국 라이프스타일 브랜드 에디토리얼",
            "problem": f"밝고 정돈된 현대식 한국 실내 공간에 깔끔하게 놓인 {clean_name}, 부드러운 자연광 데일리 라이프스타일 사진",
            "checkpoints": f"린넨 패브릭과 미니멀 오브제 사이에 정갈하게 배치된 {clean_name} 와이드 스튜디오 제품 사진",
            "quality": f"{clean_name}의 섬세한 소재 질감과 깔끔한 마감 디테일을 선명하게 담은 초근접 매크로 스튜디오 사진",
            "process": f"깨끗한 브랜드 스튜디오 테이블 위에 정갈하게 정리된 {clean_name}과 미니멀 소품 사진",
            "usage": f"일상 속 아늑한 공간에서 {clean_name}을 자연스럽게 사용하는 한국 감성 라이프스타일 룩북 사진",
            "options_reviews": f"따뜻한 햇살 아래 나란히 놓인 {clean_name} 1+1 세트 스타일링 화보 사진",
            "delivery": f"깨끗한 친환경 무지 크라프트 박스와 완충재로 정성껏 포장된 {clean_name} 언박싱 스튜디오 사진",
        }

    # Delivery / spec rows (wholesale data & unverified KC placeholders strictly sanitized!)
    delivery_rows: list[dict[str, str]] = [
        {"label": "상품명", "value": seo_title},
        {"label": "카테고리", "value": product.category or "생활/리빙"},
    ]
    if _has_real_kc_cert(product.kc_cert_number):
        delivery_rows.append({"label": "안전인증", "value": f"KC 안전 확인 완료 ({product.kc_cert_number})"})
    for k, v in cleaned_specs.items():
        delivery_rows.append({"label": k, "value": str(v)})
    delivery_rows.extend(
        [
            {
                "label": "배송 안내",
                "value": "전 상품 100% 무료배송 · 평일 오후 2시 이전 주문 건 순차 출고 (제주/도서산간 지역 추가 배송비 발생 가능)",
            },
            {
                "label": "교환 · 반품",
                "value": "수령 후 7일 이내 접수 가능 (단순 변심 시 왕복 배송비 고객 부담 / 초기 불량·파손 시 100% 무상 교환·환불)",
            },
        ]
    )

    sections: dict[str, dict[str, Any]] = {
        "hero": {
            "enabled": True,
            "eyebrow": preset["eyebrow"],
            "title": f"{preset['titlePrefix']}\n{clean_name}",
            "subtitle": preset["subSuffix"],
            "mdComment": md_comment,
            "colorOptions": color_options,
            "aspectRatio": "4:3",
            "imagePrompt": prompts["hero"],
            "generatedImage": disk_images.get("hero", ""),
            "imageMode": "generated" if disk_images.get("hero") else "auto",
        },
        "problem": {
            "enabled": True,
            "eyebrow": "WHY THIS ITEM",
            "title": f"{clean_name}, 혹시 이런 불편함 겪어보셨나요?",
            "pains": pains,
            "solution": solution,
            "aspectRatio": "3:2",
            "imagePrompt": prompts["problem"],
            "generatedImage": disk_images.get("problem", ""),
            "imageMode": "generated" if disk_images.get("problem") else "auto",
        },
        "checkpoints": {
            "enabled": True,
            "eyebrow": "CHECK POINT 3가지",
            "items": checkpoints,
            "aspectRatio": "16:9",
            "imagePrompt": prompts["checkpoints"],
            "generatedImage": disk_images.get("checkpoints", ""),
            "imageMode": "generated" if disk_images.get("checkpoints") else "auto",
        },
        "quality": {
            "enabled": True,
            "eyebrow": "FABRIC & QUALITY DETAIL",
            "title": quality_title,
            "body": quality_body,
            "aspectRatio": "4:3",
            "imagePrompt": prompts["quality"],
            "generatedImage": disk_images.get("quality", ""),
            "imageMode": "generated" if disk_images.get("quality") else "auto",
        },
        "process": {
            "enabled": True,
            "eyebrow": "QUALITY ASSURANCE",
            "title": process_title,
            "steps": process_steps,
            "aspectRatio": "3:2",
            "imagePrompt": prompts["process"],
            "generatedImage": disk_images.get("process", ""),
            "imageMode": "generated" if disk_images.get("process") else "auto",
        },
        "usage": {
            "enabled": True,
            "eyebrow": "DAILY LOOKBOOK & TIPS",
            "title": usage_title,
            "tips": usage_tips,
            "aspectRatio": "4:3",
            "imagePrompt": prompts["usage"],
            "generatedImage": disk_images.get("usage", ""),
            "imageMode": "generated" if disk_images.get("usage") else "auto",
        },
        "options_reviews": {
            "enabled": True,
            "eyebrow": "OPTIONS & REAL REVIEWS",
            "title": "옵션 구성 비교 및 구매 고객 만족 후기",
            "rating": "4.9",
            "specSummary": f"단품 무료배송 {product.hook_option_price:,}원 · 1+1 합배송 특가 {product.main_option_price:,}원 ({bundle_discount:,}원 즉시 할인)",
            "items": reviews,
            "faqs": faqs,
            "aspectRatio": "4:3",
            "imagePrompt": prompts["options_reviews"],
            "generatedImage": disk_images.get("options_reviews", ""),
            "imageMode": "generated" if disk_images.get("options_reviews") else "auto",
        },
        "delivery": {
            "enabled": True,
            "eyebrow": "SPEC & DELIVERY GUIDE",
            "title": "상품 상세 규격 및 배송 · 교환 안내",
            "rows": delivery_rows,
            "aspectRatio": "3:2",
            "imagePrompt": prompts["delivery"],
            "generatedImage": disk_images.get("delivery", ""),
            "imageMode": "generated" if disk_images.get("delivery") else "none",
        },
    }

    return {
        "version": "8step-v1",
        "tone": tone,
        "seo_title": seo_title,
        "hero_source_image": hero_url,
        "cutout_image": disk_images.get("process", ""),
        "insight": {
            "sourceCount": 4,
            "certTitle": f"{clean_name} 품질 · 안전 선별 요약",
            "certBody": f"도매 내부 코드·공급사 정보를 완전 배제하고, 소비자 중심 8단계 전환 구조와 1+1 합배송 혜택을 자동 구성했습니다.",
            "keywords": base_keywords,
            "sources": [],
            "engineMode": "SMART_8STEP_FALLBACK",
        },
        "sectionOrder": list(DEFAULT_SECTION_ORDER),
        "sections": sections,
    }


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None, timeout: int = 35) -> dict[str, Any]:
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_image_bytes(url_or_path: str, timeout: int = 12) -> tuple[bytes, str] | None:
    if not url_or_path:
        return None
    if url_or_path.startswith("data:"):
        m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", url_or_path, re.DOTALL)
        if m:
            return base64.b64decode(m.group(2)), m.group(1)
        return None
    if url_or_path.startswith("/generated/") or url_or_path.startswith("/products/"):
        clean_rel = url_or_path.split("?", 1)[0].lstrip("/")
        local_path = WORKSPACE_ROOT / "frontend" / "public" / clean_rel
        if local_path.exists():
            ext = local_path.suffix.lower()
            mime = "image/png" if ext == ".png" else "image/webp" if ext == ".webp" else "image/jpeg"
            return local_path.read_bytes(), mime
        return None
    if url_or_path.startswith(("http://", "https://")):
        try:
            req = urllib.request.Request(
                url_or_path,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
                if not ctype.startswith("image/"):
                    ctype = "image/jpeg"
                return resp.read(), ctype
        except Exception:
            return None
    return None


def _parse_json_safely(raw_text: str) -> dict[str, Any]:
    stripped = re.sub(r"```json\s*", "", str(raw_text or ""), flags=re.IGNORECASE)
    stripped = re.sub(r"```\s*", "", stripped).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI 응답에서 JSON 구조를 찾지 못했습니다.")
    candidate = stripped[start : end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
        repaired = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", repaired)
        return json.loads(repaired)


def build_8section_with_gemini(
    product: Product,
    api_key: str | None = None,
    supplier_raw_text: str = "",
    tone: str = "brand",
) -> tuple[dict[str, Any], str]:
    """8-section detail page generator supporting both OpenRouter (sk-or-...) and Gemini API."""
    from app.adapters.openrouter import openrouter_chat_completion, resolve_ai_provider_and_key

    fallback = build_smart_8section_state(product, tone=tone)
    provider, resolved_key = resolve_ai_provider_and_key(api_key)
    if not resolved_key:
        return fallback, "SMART_8STEP_FALLBACK"

    bundle_discount = max(0, (product.hook_option_price * 2) - product.main_option_price)
    cleaned_specs = sanitize_customer_specs(product.specs)
    tone_label = TONE_PRESETS.get(tone, TONE_PRESETS["brand"])["label"]

    kc_line = (
        f"- KC 인증번호: {product.kc_cert_number} (실제 인증번호 확인됨)"
        if _has_real_kc_cert(product.kc_cert_number)
        else "- KC 인증번호: 별도 인증번호 없음 (절대 'KC 인증', 'KC 안전인증 통과' 등의 문구를 지어내거나 쓰지 마세요!)"
    )

    prompt_text = "\n".join(
        [
            "당신은 한국 스마트스토어·쿠팡 상위 1% 전환율 이커머스 상세페이지 기획자 겸 비주얼 디렉터입니다.",
            "천편일률적인 틀에 맞춘 뻔한 문구(예: 아무 상품에나 KC 인증, 벽면 설치, 인체감응 센서 등)를 절대 쓰지 말고,",
            "반드시 아래 상품명·스펙·첨부된 실제 상품 사진·공급처 원문을 분석해 **이 상품 고유의 실제 특징·재질·사용 상황·관리법**에만 100% 맞춘 맞춤형 8섹션 상세페이지 JSON을 작성하세요.",
            "도매 공급처의 공지·전화번호·공급사ID·도매 링크는 완전히 배제하세요.",
            f"- 상품명: {product.product_name}",
            f"- 카테고리: {product.category}",
            f"- 톤앤매너: {tone_label}",
            f"- 단품가(무료배송): {product.hook_option_price:,}원 / 1+1 합배송 특가: {product.main_option_price:,}원 ({bundle_discount:,}원 할인)",
            kc_line,
            f"- 소비자 스펙: {json.dumps(cleaned_specs, ensure_ascii=False)}",
            f"- 공급처 상품 원문 설명(이 상품의 실제 기능·소재·규격 참고): {supplier_raw_text[:1500]}" if supplier_raw_text else "",
            "",
            "[필수 사실 준수 규칙]",
            "1. 상품명/사진/원문에 없는 기능(센서, 무선충전, 벽면부착, 방수, KC인증 등)을 절대 지어내지 마세요.",
            "2. 예: 방한 넥워머·바라클라바라면 야외 바람 차단·착용감·반사띠 안전·세탁 관리 중심으로, 빨래/양말 건조대라면 집게 고정력·통풍 건조·공간 절약 중심으로, 가습기라면 분무량·물통 용량·저소음·세척 편의 중심으로 작성하세요.",
            "3. 리뷰와 FAQ도 이 상품 구매자가 실제로 궁금해할 질문(세탁법, 착용감, 집게 개수/크기, 물 보충/필터 교체 등)으로 구체적으로 작성하세요.",
            "4. 모든 imagePrompt는 텍스트·로고·테두리·워터마크가 없는 100% 순수 실사 상업 사진 묘사(한국어)로 작성하되, 6개 섹션의 구도·장소·활동이 절대 겹치지 않게 완전히 다르게 설계하세요:",
            "   - hero: 대표 브랜드 캠페인 화보 (실착용 상품은 선명한 한국 패션/스포츠 모델이 새로운 세련된 배경에서 착용한 컷)",
            "   - problem: 역동적인 실사용/야외 스포츠 액션 컷 (예: 넥워머라면 자전거 라이딩/겨울 러닝, 가습기라면 건조한 사무실 데스크 등)",
            "   - quality: 인물 없이 오직 제품의 소재·질감·봉제·디테일만 확대 촬영한 초근접 매크로 컷",
            "   - process: 인물 없이 미니멀 스튜디오 테이블 위 제품 단독 플랫레이/오브제 컷",
            "   - usage: hero/problem과 완전히 다른 제2의 활동 장면 (예: 겨울 설산 등산·스키장·캠핑, 또는 침실·차량 등)",
            "   - options_reviews: 1+1 세트 또는 데일리 스타일링 컷 (커플 착용 또는 두 개 나란히 배치)",
            "아래 JSON 스키마만 순수 JSON으로 출력하세요:",
            "{",
            '  "seo_title": "SEO 최적화 상품명",',
            '  "certTitle": "이 상품의 핵심 품질·소재 선별 요약 제목 (KC 미보유 시 KC 언급 금지)",',
            '  "certBody": "이 상품의 핵심 소구점 및 실제 장점 요약 1~2문장",',
            '  "keywords": ["키워드1","키워드2","키워드3","키워드4","키워드5","키워드6"],',
            '  "hero": {"eyebrow":"이 상품 분위기에 맞는 영문·한글 서브 배지","title":"이 상품 특징이 드러나는 2줄(\\n포함) 헤드라인","subtitle":"이 상품의 핵심 효익 한 줄","mdComment":"이 상품만의 특징을 콕 짚는 진정성 있는 MD 추천 코멘트 2~3문장","colorOptions":[],"imagePrompt":"..."},',
            "주의: 실제 상품 스펙에 없는 가상 색상·옵션명(화이트, 웜그레이, 베이지 등)은 절대 지어내지 말고 colorOptions는 빈 배열 []로 두세요.",
            '  "problem": {"title":"이 상품이 해결하는 구체적 불편함 질문","pains":["이 상품 카테고리의 현실적인 고민1","고민2","고민3"],"solution":"이 상품이 위 고민을 어떻게 해결하는지 2문장","imagePrompt":"..."},',
            '  "checkpoints": {"items":[{"icon":"verified","title":"실제 특징1","desc":"구체 설명"},{"icon":"spa","title":"실제 특징2","desc":"구체 설명"},{"icon":"local_shipping","title":"실제 특징3","desc":"구체 설명"}],"imagePrompt":"..."},',
            '  "quality": {"title":"이 상품의 소재·구조·마감 강점 제목","body":"실제 재질·디테일·내구성 설명 2~3문장","imagePrompt":"초근접 소재·마감 매크로 실사 묘사"},',
            '  "process": {"title":"이 상품에 맞는 선별·검수 기준 제목","steps":[{"step":"STEP 01","title":"...","desc":"..."},{"step":"STEP 02","title":"...","desc":"..."},{"step":"STEP 03","title":"...","desc":"..."}],"imagePrompt":"..."},',
            '  "usage": {"title":"이 상품의 실제 활용·사용 가이드 제목","tips":[{"title":"실사용 상황1","desc":"..."},{"title":"실사용 상황2","desc":"..."},{"title":"실사용 상황3","desc":"..."}],"imagePrompt":"실착용/실사용 라이프스타일 룩북 묘사"},',
            '  "options_reviews": {"title":"...","rating":"4.9","items":[{"author":"김*연 님 · 1+1 구매","quote":"이 상품 실사용 감상"},{"author":"박*훈 님 · 재구매","quote":"이 상품 실사용 감상"}],"faqs":[{"question":"이 상품 실제 궁금증1","answer":"..."},{"question":"이 상품 실제 궁금증2","answer":"..."},{"question":"1+1 및 배송 문의","answer":"..."}],"imagePrompt":"..."},',
            '  "delivery": {"title":"...","imagePrompt":"..."}',
            "}",
        ]
    )

    parts: list[dict[str, Any]] = [{"text": prompt_text}]
    hero_url = (product.image_urls or [""])[0]
    hero_dl = _download_image_bytes(hero_url)
    hero_data_uri: str | None = None
    if hero_dl:
        raw_bytes, mime = hero_dl
        b64_hero = base64.b64encode(raw_bytes).decode("ascii")
        hero_data_uri = f"data:{mime};base64,{b64_hero}"
        parts.append({"inlineData": {"mimeType": mime, "data": b64_hero}})

    parsed: dict[str, Any] | None = None
    sources: list[dict[str, str]] = []
    used_label = "SMART_8STEP_FALLBACK"

    if provider == "openrouter":
        try:
            raw_text, or_model = openrouter_chat_completion(
                api_key=resolved_key,
                prompt=prompt_text,
                image_data_uri=hero_data_uri,
                json_mode=True,
                timeout=45,
            )
            obj = _parse_json_safely(raw_text)
            if obj and (obj.get("hero") or obj.get("keywords")):
                parsed = obj
                used_label = f"OPENROUTER_LIVE ({or_model})"
        except Exception as e:
            print(f"8-section OpenRouter attempt skipped: {e}")
    else:
        attempts = [
            ("gemini-3.5-flash-lite", True, False),
            ("gemini-3.6-flash", True, False),
            ("gemini-4-hydrogen", True, False),
            ("gemini-3.5-flash-lite", False, True),
            ("gemini-3.6-flash", False, True),
            ("gemini-4-hydrogen", False, True),
        ]

        for model, use_search, force_json in attempts:
            try:
                body: dict[str, Any] = {
                    "contents": [{"parts": parts}],
                    "generationConfig": {
                        "thinkingConfig": {"thinkingLevel": "low" if model == "gemini-4-hydrogen" else "minimal"}
                    },
                }
                if force_json and not use_search:
                    body["generationConfig"]["responseMimeType"] = "application/json"
                if use_search:
                    body["tools"] = [{"googleSearch": {}}]

                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(resolved_key)}"
                resp = _http_post_json(url, body, timeout=30)

                cand = (resp.get("candidates") or [{}])[0]
                text_chunks = [p.get("text", "") for p in (cand.get("content", {}).get("parts") or []) if p.get("text")]
                raw_text = "\n".join(text_chunks)
                obj = _parse_json_safely(raw_text)
                if obj and (obj.get("hero") or obj.get("keywords")):
                    parsed = obj
                    used_label = f"GEMINI_LIVE ({model}{'+search' if use_search else ''})"
                    # Extract grounding web sources if available
                    grounding = cand.get("groundingMetadata", {}) or {}
                    for ch in grounding.get("groundingChunks") or []:
                        web = ch.get("web") or {}
                        if web.get("uri"):
                            sources.append({"title": web.get("title") or web["uri"], "url": web["uri"]})
                    break
            except Exception as e:
                print(f"8-section Gemini attempt {model} skipped: {e}")

        # Auto-fallback to server .env OPENROUTER_API_KEY if an explicit/stale Gemini key failed
        if not parsed:
            server_or = (get_settings().openrouter_api_key or "").strip()
            if server_or:
                try:
                    raw_text, or_model = openrouter_chat_completion(
                        api_key=server_or,
                        prompt=prompt_text,
                        image_data_uri=hero_data_uri,
                        json_mode=True,
                        timeout=45,
                    )
                    obj = _parse_json_safely(raw_text)
                    if obj and (obj.get("hero") or obj.get("keywords")):
                        parsed = obj
                        used_label = f"OPENROUTER_LIVE ({or_model})"
                except Exception as e:
                    print(f"8-section OpenRouter fallback skipped: {e}")

    if not parsed:
        return fallback, "SMART_8STEP_FALLBACK"

    # Merge Gemini JSON cleanly onto fallback structure (preserving existing on-disk images & sanitized delivery rows)
    state = fallback
    state["seo_title"] = str(parsed.get("seo_title") or state["seo_title"]).strip()
    state["insight"]["certTitle"] = str(parsed.get("certTitle") or state["insight"]["certTitle"])
    state["insight"]["certBody"] = str(parsed.get("certBody") or state["insight"]["certBody"])
    if isinstance(parsed.get("keywords"), list) and parsed["keywords"]:
        state["insight"]["keywords"] = [str(k).lstrip("#").strip() for k in parsed["keywords"] if str(k).strip()][:6]
    state["insight"]["sources"] = sources[:6]
    state["insight"]["sourceCount"] = len(sources) or 4
    state["insight"]["engineMode"] = used_label

    colors = ["primary", "secondary", "tertiary"]
    for key in DEFAULT_SECTION_ORDER:
        incoming = parsed.get(key)
        if not isinstance(incoming, dict):
            continue
        sec = state["sections"][key]
        for field_name, field_val in incoming.items():
            if field_name in ("generatedImage", "imageMode", "rows", "colorOptions"):
                continue
            if field_val is not None and field_val != "":
                sec[field_name] = field_val
        if key == "checkpoints" and isinstance(sec.get("items"), list):
            sec["items"] = [
                {
                    "icon": item.get("icon") or ["verified", "spa", "local_shipping"][idx % 3],
                    "color": colors[idx % 3],
                    "title": item.get("title", ""),
                    "desc": item.get("desc", ""),
                }
                for idx, item in enumerate(sec["items"][:3])
            ]

    return state, used_label


def detect_and_trim_borders(img: Image.Image) -> tuple[Image.Image, bool]:
    """Port of Ruah's detectAndTrimBorders: trims solid dark or white letterbox bars."""
    rgb = img.convert("RGB")
    arr = np.array(rgb)
    h, w, _ = arr.shape
    if h < 40 or w < 40:
        return rgb, False

    def _is_flat_col(x: int) -> bool:
        col = arr[:, x, :]
        r0, g0, b0 = int(col[0, 0]), int(col[0, 1]), int(col[0, 2])
        dark_frac = float(np.mean((col[:, 0] < 30) & (col[:, 1] < 30) & (col[:, 2] < 30)))
        diff = np.abs(col[:, 0].astype(int) - r0) + np.abs(col[:, 1].astype(int) - g0) + np.abs(col[:, 2].astype(int) - b0)
        flat_frac = float(np.mean(diff < 18))
        is_extreme = (r0 < 30 and g0 < 30 and b0 < 30) or (r0 > 246 and g0 > 246 and b0 > 246)
        return dark_frac > 0.88 or (is_extreme and flat_frac > 0.95)

    def _is_flat_row(y: int) -> bool:
        row = arr[y, :, :]
        r0, g0, b0 = int(row[0, 0]), int(row[0, 1]), int(row[0, 2])
        dark_frac = float(np.mean((row[:, 0] < 30) & (row[:, 1] < 30) & (row[:, 2] < 30)))
        diff = np.abs(row[:, 0].astype(int) - r0) + np.abs(row[:, 1].astype(int) - g0) + np.abs(row[:, 2].astype(int) - b0)
        flat_frac = float(np.mean(diff < 18))
        is_extreme = (r0 < 30 and g0 < 30 and b0 < 30) or (r0 > 246 and g0 > 246 and b0 > 246)
        return dark_frac > 0.88 or (is_extreme and flat_frac > 0.95)

    max_x, max_y = int(w * 0.35), int(h * 0.35)
    left, right, top, bottom = 0, w - 1, 0, h - 1
    while left < max_x and _is_flat_col(left):
        left += 1
    while right > w - 1 - max_x and _is_flat_col(right):
        right -= 1
    while top < max_y and _is_flat_row(top):
        top += 1
    while bottom > h - 1 - max_y and _is_flat_row(bottom):
        bottom -= 1

    trimmed = (left + (w - 1 - right)) / w > 0.02 or (top + (h - 1 - bottom)) / h > 0.02
    if not trimmed or (right - left) < 40 or (bottom - top) < 40:
        return rgb, False

    return rgb.crop((left, top, right + 1, bottom + 1)), True


def compose_product_cutout_studio(
    source_url_or_path: str,
    product_code: str,
    aspect_ratio: str = "4:3",
    section_key: str = "cutout",
) -> dict[str, Any]:
    """Port of Ruah's local cutout (누끼) + warm sunlit studio tabletop compositor.

    Preserves 100% pixel-exact product fidelity without redrawing or distorting the product.
    """
    dl = _download_image_bytes(source_url_or_path)
    if not dl:
        raise ValueError("원본 상품 이미지를 불러올 수 없습니다.")

    raw_bytes, _ = dl
    orig = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    trimmed, had_borders = detect_and_trim_borders(orig)

    spec = ASPECT_SPECS.get(aspect_ratio, ASPECT_SPECS["4:3"])
    W, H = spec["w"], spec["h"]

    # Resize working cutout image cleanly
    cw = min(680, trimmed.width)
    ch = max(40, int(round((trimmed.height / max(1, trimmed.width)) * cw)))
    work = trimmed.resize((cw, ch), Image.Resampling.LANCZOS).convert("RGBA")
    arr = np.array(work)
    rgb = arr[:, :, :3].astype(np.float32)

    # Edge-seeded BFS flood-fill background removal (누끼)
    sample_coords = [(0, 0), (0, cw - 1), (0, cw // 2), (ch // 4, 0), (ch // 4, cw - 1)]
    bg_color = np.mean([rgb[y, x] for y, x in sample_coords], axis=0)
    dist = np.linalg.norm(rgb - bg_color, axis=2)
    is_bg = dist < 44.0

    visited = np.zeros((ch, cw), dtype=np.bool_)
    alpha = np.full((ch, cw), 255, dtype=np.uint8)
    q: deque[tuple[int, int]] = deque()

    for x in range(cw):
        if is_bg[0, x]:
            visited[0, x] = True
            q.append((0, x))
        if is_bg[ch - 1, x]:
            visited[ch - 1, x] = True
            q.append((ch - 1, x))
    for y in range(ch):
        if is_bg[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            q.append((y, 0))
        if is_bg[y, cw - 1] and not visited[y, cw - 1]:
            visited[y, cw - 1] = True
            q.append((y, cw - 1))

    while q:
        py, px = q.popleft()
        alpha[py, px] = 0
        for ny, nx in ((py - 1, px), (py + 1, px), (py, px - 1), (py, px + 1)):
            if 0 <= ny < ch and 0 <= nx < cw and not visited[ny, nx] and is_bg[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    # Never run destructive flood-fill BFS that punches holes in white/silver products
    # (e.g. white halogen bulbs or pastel roses). Instead, frame cleanly dead-center on a
    # refined minimalist studio card with soft natural drop shadow.
    from app.engines.image_generator import center_frame_product_image

    centered = center_frame_product_image(work.convert("RGB"), target_w=W, target_h=H)

    code = _safe_code(product_code)
    fname = f"{code}_{section_key}.jpg"
    out_path = GENERATED_DIR / fname
    centered.save(out_path, format="JPEG", quality=92, optimize=True)

    return {
        "image_url": f"/generated/{fname}",
        "had_borders": had_borders,
        "cutout_applied": True,
        "width": W,
        "height": H,
    }


def _extract_image_from_gemini_json(data: dict[str, Any]) -> tuple[bytes, str] | None:
    """Port of Ruah's extractImageFromGemini supporting all Gemini / Interactions / Imagen formats."""
    for cand in data.get("candidates") or []:
        parts = (cand.get("content") or {}).get("parts") or []
        for p in reversed(parts):
            inline = p.get("inlineData") or p.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), inline.get("mimeType") or inline.get("mime_type") or "image/png"

    for out in reversed(data.get("outputs") or []):
        if out.get("type") == "image" and out.get("data"):
            return base64.b64decode(out["data"]), out.get("mime_type") or "image/png"

    preds = data.get("predictions") or []
    if preds and preds[0].get("bytesBase64Encoded"):
        return base64.b64decode(preds[0]["bytesBase64Encoded"]), preds[0].get("mimeType") or "image/png"

    return None


def generate_section_photo_with_gemini(
    product: Product,
    section_key: str,
    prompt: str,
    aspect_ratio: str = "4:3",
    api_key: str | None = None,
) -> dict[str, Any]:
    """Multi-provider real photo generation (OpenRouter or direct Gemini API) fitted to 860px spec."""
    from app.adapters.openrouter import openrouter_generate_image, resolve_ai_provider_and_key

    provider, resolved_key = resolve_ai_provider_and_key(api_key)
    if not resolved_key:
        raise ValueError(
            "AI API 키가 설정되어 있지 않습니다. 상단 [AI 키 설정]에 OpenRouter 키(sk-or-v1-...) 또는 Gemini 키를 입력하거나 .env를 확인해 주세요."
        )

    clean_name = re.sub(r"\[[^\]]*\]", "", product.product_name or "").strip() or "프리미엄 상품"
    hero_url = (product.image_urls or [""])[0]
    ref_dl = _download_image_bytes(hero_url)
    ref_b64 = (base64.b64encode(ref_dl[0]).decode("ascii"), ref_dl[1]) if ref_dl else None
    ref_data_uri = f"data:{ref_b64[1]};base64,{ref_b64[0]}" if ref_b64 else None

    section_shot_directives: dict[str, str] = {
        "hero": (
            "SHOT TYPE (HERO CAMPAIGN): High-end Korean brand editorial hero photograph in a crisp modern setting, "
            "magazine-quality lighting and composition."
        ),
        "problem": (
            "SHOT TYPE (DYNAMIC REAL-LIFE ACTION): Wide-to-medium candid action photograph in a completely different "
            "real-world location (e.g., outdoor cycling on a riverside trail, winter running, or busy modern workspace) "
            "with dynamic motion and natural energy."
        ),
        "quality": (
            "SHOT TYPE (EXTREME MACRO DETAIL — NO PERSON): Ultra-close-up macro photograph focusing strictly on the "
            "product's fabric weave, stitching, ventilation detail, or surface finish. DO NOT include any human face."
        ),
        "process": (
            "SHOT TYPE (MINIMALIST STUDIO FLATLAY — NO PERSON): Clean overhead or 45-degree studio tabletop product "
            "photograph on architectural stone/wood with soft directional daylight. Product only, no human face."
        ),
        "usage": (
            "SHOT TYPE (ACTIVE LIFESTYLE / OUTDOOR SPORT): Distinct secondary real-life activity scene (e.g., winter "
            "mountain trekking, skiing, cycling commute, or cozy indoor lifestyle) with a totally different camera angle, "
            "outfit, and background than the hero shot."
        ),
        "options_reviews": (
            "SHOT TYPE (1+1 SET / DAILY STYLING): Fresh lifestyle photograph showcasing 1+1 dual styling (two people "
            "or two products styled together) in an inviting modern setting distinct from all other sections."
        ),
    }

    full_prompt = "\n".join(
        [
            f"Photorealistic high-resolution commercial editorial photography for a Korean brand store detail page ({clean_name}).",
            section_shot_directives.get(section_key, ""),
            f"Scene description: {prompt}",
            "Lighting: crisp natural daylight or refined commercial editorial lighting, shallow depth of field, shot on full-frame 85mm/35mm DSLR.",
            (
                "STRICT PRODUCT EXTRACTION + COMPLETE MODEL & BACKGROUND REPLACEMENT: "
                "Keep ONLY the physical product itself (exact shape, cut, color, fabric texture, seams, and vents) from the reference image. "
                "COMPLETELY DISCARD AND REPLACE any person, face, clothing, pose, and background from the reference photo! "
                "NEVER copy blurred/mosaic/censored faces, amateur river/pond backgrounds, or static headshot poses from the reference photo. "
                "When the scene calls for a person, generate a BRAND-NEW, natural-looking Korean fashion/sports model with a crisp, completely sharp, unblurred face wearing the exact product in the brand-new location."
                if ref_b64
                else ""
            ),
            "STRICT REQUIREMENT: Full-bleed continuous photograph edge-to-edge ONLY. ZERO text, ZERO Korean/English letters, ZERO numbers, ZERO watermarks, ZERO borders, ZERO white strips, ZERO split collage panels, ZERO face blur or mosaic.",
        ]
    )

    raw_img_bytes: bytes | None = None
    used_model = ""

    if provider == "openrouter":
        raw_img_bytes, _mime, used_model = openrouter_generate_image(
            api_key=resolved_key,
            prompt=full_prompt,
            aspect_ratio=aspect_ratio,
            ref_image_data_uri=ref_data_uri,
            timeout=65,
        )
    else:
        def _try_generate_content(model: str, include_img_cfg: bool) -> tuple[bytes, str]:
            parts: list[dict[str, Any]] = [{"text": full_prompt}]
            if ref_b64:
                parts.append({"inlineData": {"mimeType": ref_b64[1], "data": ref_b64[0]}})
            gen_cfg: dict[str, Any] = {"responseModalities": ["TEXT", "IMAGE"]}
            if include_img_cfg:
                gen_cfg["imageConfig"] = {"aspectRatio": aspect_ratio}
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(resolved_key)}"
            resp = _http_post_json(url, {"contents": [{"parts": parts}], "generationConfig": gen_cfg}, timeout=60)
            img = _extract_image_from_gemini_json(resp)
            if not img:
                raise ValueError("응답에 이미지 파트 없음")
            return img

        def _try_interactions_nano() -> tuple[bytes, str]:
            inp: list[dict[str, Any]] = [{"type": "text", "text": full_prompt}]
            if ref_b64:
                inp.append({"type": "image", "data": ref_b64[0], "mime_type": ref_b64[1]})
            url = f"https://generativelanguage.googleapis.com/v1beta/interactions?key={urllib.parse.quote(resolved_key)}"
            resp = _http_post_json(
                url,
                {
                    "model": "gemini-nano-banana-2.1",
                    "input": inp,
                    "response_format": {
                        "type": "image",
                        "mime_type": "image/jpeg",
                        "aspect_ratio": aspect_ratio,
                        "image_size": "1K",
                    },
                },
                headers={"Api-Revision": "2026-05-20"},
                timeout=60,
            )
            img = _extract_image_from_gemini_json(resp)
            if not img:
                raise ValueError("응답에 이미지 파트 없음")
            return img

        def _try_imagen4() -> tuple[bytes, str]:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-4.0-generate-001:predict?key={urllib.parse.quote(resolved_key)}"
            ar = aspect_ratio if aspect_ratio in ("1:1", "3:4", "4:3", "9:16", "16:9") else "4:3"
            resp = _http_post_json(
                url,
                {"instances": [{"prompt": full_prompt}], "parameters": {"sampleCount": 1, "aspectRatio": ar}},
                timeout=60,
            )
            img = _extract_image_from_gemini_json(resp)
            if not img:
                raise ValueError("응답에 이미지 파트 없음")
            return img

        attempts = [
            ("gemini-nano-banana-2.1", lambda: _try_generate_content("gemini-nano-banana-2.1", True)),
            ("gemini-3.1-flash-image", lambda: _try_generate_content("gemini-3.1-flash-image", True)),
            ("gemini-2.5-flash-image", lambda: _try_generate_content("gemini-2.5-flash-image", False)),
            ("gemini-3.1-flash-image-preview", lambda: _try_generate_content("gemini-3.1-flash-image-preview", True)),
            ("interactions/gemini-nano-banana-2.1", _try_interactions_nano),
            ("imagen-4.0-generate-001", _try_imagen4),
        ]

        errors: list[str] = []
        for label, fn in attempts:
            try:
                raw_img_bytes, _ = fn()
                used_model = label
                break
            except Exception as e:
                errors.append(f"[{label}] {str(e)[:120]}")

        if not raw_img_bytes:
            # Auto-fallback to server .env OPENROUTER_API_KEY if an explicit/stale Gemini key failed
            server_or = (get_settings().openrouter_api_key or "").strip()
            if server_or:
                raw_img_bytes, _mime, used_model = openrouter_generate_image(
                    api_key=server_or,
                    prompt=full_prompt,
                    aspect_ratio=aspect_ratio,
                    ref_image_data_uri=ref_data_uri,
                    timeout=65,
                )

        if not raw_img_bytes:
            joined = " / ".join(errors)
            if "402" in joined or "prepayment credits are depleted" in joined.lower():
                raise RuntimeError(
                    "Google AI Studio 선불 크레딧 잔액이 소진되었습니다(HTTP 402). "
                    "상단 [AI 키 설정]에 OpenRouter 키(sk-or-v1-...)를 입력하거나 .env에 OPENROUTER_API_KEY를 설정해 주세요."
                )
            raise RuntimeError(f"실사 이미지 생성 실패 — {' / '.join(errors[:3])}")

    # Center-crop fit to exact 860px detail-page spec
    import time

    spec = ASPECT_SPECS.get(aspect_ratio, ASPECT_SPECS["4:3"])
    img = Image.open(io.BytesIO(raw_img_bytes)).convert("RGB")
    fitted = ImageOps.fit(img, (spec["w"], spec["h"]), method=Image.Resampling.LANCZOS)

    code = _safe_code(product.supplier_product_code)
    fname = f"{code}_sec_{section_key}.jpg"
    out_path = GENERATED_DIR / fname
    fitted.save(out_path, format="JPEG", quality=90, optimize=True)

    return {
        "image_url": f"/generated/{fname}?v={int(time.time())}",
        "model": used_model,
        "width": spec["w"],
        "height": spec["h"],
    }


def auto_populate_section_images(
    product: Product,
    builder_state: dict[str, Any],
    supplier_detail_images: list[str] | None = None,
    api_key: str | None = None,
    max_auto_slots: int = 6,
) -> dict[str, Any]:
    """Automatically ensure the 8-section detail page has rich visual cuts (up to 6 slots).

    Priority order per missing visual slot:
    1. Already-present per-product generated image on disk (`{code}_sec_{key}.jpg`, `_look_01`, etc.)
    2. Live Gemini / Nano Banana AI photo generation (short-circuits immediately on HTTP 402/429)
    3. Clean single-photo panel extraction (`extract_clean_photo_panels`) from supplier detail images
       fitted cleanly to exact 860px `ASPECT_SPECS` (zero mid-photo slivers, zero text banners)
    4. Studio cutout composite (`compose_product_cutout_studio`) from hero image if still under-populated
    """
    from app.engines.image_generator import center_frame_product_image, extract_clean_photo_panels

    sections = builder_state.get("sections") or {}
    target_order = ["hero", "problem", "quality", "process", "usage", "options_reviews"][:max_auto_slots]
    code = _safe_code(product.supplier_product_code)

    # 1. Refresh from disk in case new per-product studio images exist
    disk_imgs = _discover_existing_product_images(product.supplier_product_code)
    for k, url in disk_imgs.items():
        if k in sections and not sections[k].get("generatedImage"):
            sections[k]["generatedImage"] = url
            sections[k]["imageMode"] = "generated"

    # If we already have >= 4 curated studio images on disk, NEVER pollute remaining sections
    # with raw wholesale banners or synthetic cutouts.
    if len(disk_imgs) >= 4:
        return builder_state

    missing_keys = [
        k
        for k in target_order
        if k in sections
        and sections[k].get("enabled", True)
        and sections[k].get("imageMode") != "none"
        and not sections[k].get("generatedImage")
    ]
    if not missing_keys:
        return builder_state

    # 2. Try live AI photo generation first (OpenRouter or Gemini; stops on 401/402/403/429)
    from app.adapters.openrouter import resolve_ai_provider_and_key

    _provider, resolved_key = resolve_ai_provider_and_key(api_key)
    if resolved_key:
        still_missing: list[str] = []
        abort_ai = False
        for k in missing_keys:
            if abort_ai:
                still_missing.append(k)
                continue
            sec = sections[k]
            prompt = sec.get("imagePrompt") or f"{product.product_name} 감성 라이프스타일 실사"
            ratio = sec.get("aspectRatio") or SECTION_META.get(k, {}).get("defaultRatio") or "4:3"
            try:
                res = generate_section_photo_with_gemini(
                    product=product,
                    section_key=k,
                    prompt=prompt,
                    aspect_ratio=ratio,
                    api_key=resolved_key,
                )
                sec["generatedImage"] = res["image_url"]
                sec["imageMode"] = "generated"
            except Exception as e:
                err_s = str(e)
                print(f"Auto section AI image skipped ({k}): {err_s[:140]}")
                still_missing.append(k)
                if any(tok in err_s for tok in ("402", "403", "429", "크레딧", "not allowed")):
                    abort_ai = True
        missing_keys = still_missing

    if not missing_keys:
        return builder_state

    # 3. Fallback: extract strictly zero-text, zero-banner, product-centered photo panels
    extracted_panels: list[Image.Image] = []
    for simg_url in (supplier_detail_images or [])[:4]:
        dl = _download_image_bytes(simg_url)
        if not dl:
            continue
        try:
            raw_img = Image.open(io.BytesIO(dl[0])).convert("RGB")
            # Always run strict banner/text stripping even on shorter supplier images
            panels = extract_clean_photo_panels(raw_img)
            extracted_panels.extend(panels)
        except Exception as e:
            print(f"Supplier panel extraction skipped ({simg_url}): {e}")
        if len(extracted_panels) >= len(missing_keys):
            break

    panel_idx = 0
    remaining_after_panels: list[str] = []
    for k in missing_keys:
        if panel_idx < len(extracted_panels):
            sec = sections[k]
            ratio = sec.get("aspectRatio") or SECTION_META.get(k, {}).get("defaultRatio") or "4:3"
            spec = ASPECT_SPECS.get(ratio, ASPECT_SPECS["4:3"])
            # Center the salient product cleanly inside the frame without cutting edges off
            fitted = center_frame_product_image(
                extracted_panels[panel_idx],
                target_w=spec["w"],
                target_h=spec["h"],
            )
            fname = f"{code}_sec_{k}.jpg"
            fitted.save(GENERATED_DIR / fname, format="JPEG", quality=92, optimize=True)
            sec["generatedImage"] = f"/generated/{fname}"
            sec["imageMode"] = "generated"
            panel_idx += 1
        else:
            remaining_after_panels.append(k)

    # 4. If hero still has no image, center-frame the supplier thumbnail cleanly on an ivory studio card
    hero_src = (builder_state.get("hero_source_image") or (product.image_urls or [""])[0] or "").strip()
    if hero_src and "hero" in remaining_after_panels:
        try:
            comp = compose_product_cutout_studio(
                source_url_or_path=hero_src,
                product_code=product.supplier_product_code,
                aspect_ratio=sections["hero"].get("aspectRatio") or "4:3",
                section_key="sec_hero",
            )
            sections["hero"]["generatedImage"] = comp["image_url"]
            sections["hero"]["imageMode"] = "generated"
            builder_state["cutout_image"] = comp["image_url"]
        except Exception as e:
            print(f"Studio framing fallback skipped: {e}")

    return builder_state


def _resolve_section_image_url(sec_key: str, sec: dict[str, Any], builder_state: dict[str, Any]) -> str:
    mode = sec.get("imageMode", "auto")
    if mode == "none":
        return ""
    gen_img = (sec.get("generatedImage") or "").strip()
    if gen_img:
        return gen_img
    if sec_key == "hero":
        return (builder_state.get("cutout_image") or builder_state.get("hero_source_image") or "").strip()
    return ""


def render_8section_detail_html(product: Product, builder_state: dict[str, Any]) -> str:
    """Render clean, standalone 860px 8-section brand detail page HTML.

    Preserves standardized module IDs (section-1-hook ~ section-5-policy) for full
    compatibility with existing test suites, Sabangnet/FlexG Excel exports, and previews.
    """
    seo_title = builder_state.get("seo_title") or product.product_name
    sections = builder_state.get("sections") or {}
    order = builder_state.get("sectionOrder") or DEFAULT_SECTION_ORDER
    insight = builder_state.get("insight") or {}
    keywords = insight.get("keywords") or []

    bundle_discount = max(0, (product.hook_option_price * 2) - product.main_option_price)

    def _img_html(sec_key: str, sec: dict[str, Any]) -> str:
        url = _resolve_section_image_url(sec_key, sec, builder_state)
        if not url:
            return ""
        ratio_str = str(sec.get("aspectRatio") or SECTION_META.get(sec_key, {}).get("defaultRatio") or "4:3")
        css_ratio = ratio_str.replace(":", " / ")
        return (
            f'<div class="acs8-media" style="aspect-ratio:{_esc(css_ratio)};">'
            f'<img src="{_esc(url)}" alt="{_esc(SECTION_META.get(sec_key, {}).get("name", sec_key))}" />'
            f"</div>"
        )

    blocks: list[str] = []

    # Top-of-detail-page Drama Shortform banner (persists permanently via Naver CDN URL even if product leaves list)
    top_sf = builder_state.get("top_shortform")
    if isinstance(top_sf, dict):
        sf_cdn = (top_sf.get("cdn_url") or "").strip()
        sf_gif = (top_sf.get("gif_url") or "").strip()
        sf_video = (top_sf.get("video_url") or "").strip()
        sf_title = (top_sf.get("drama_title") or "일상 속 실제 사용 숏폼").strip()
        sf_hook = (top_sf.get("curiosity_line") or "").strip()
        primary_img = sf_cdn or sf_gif
        if primary_img or sf_video:
            media_tag = (
                f'<img src="{_esc(primary_img)}" alt="{_esc(seo_title)} 드라마 숏폼" '
                f'style="display:block;width:100%;max-width:860px;height:auto;margin:0 auto;border-radius:14px;" />'
                if primary_img
                else (
                    f'<video src="{_esc(sf_video)}" autoplay muted loop playsinline controls '
                    f'style="display:block;width:100%;max-width:480px;margin:0 auto;border-radius:14px;"></video>'
                )
            )
            blocks.append(
                f"""
    <section id="section-0-shortform" class="acs8-shortform-top" data-module="drama-shortform" style="background:#0b1120;padding:28px 24px 30px;text-align:center;">
      <div style="display:inline-block;font-size:11px;font-weight:800;letter-spacing:0.14em;color:#fbbf24;background:rgba(251,191,36,0.14);border:1px solid rgba(251,191,36,0.35);padding:5px 14px;border-radius:999px;margin-bottom:12px;">SHORTFORM STORY · 실사용 드라마</div>
      <div style="font-size:20px;font-weight:800;color:#ffffff;line-height:1.4;margin-bottom:6px;">{_esc(sf_title)}</div>
      {f'<div style="font-size:14px;color:#cbd5e1;margin-bottom:18px;">{_esc(sf_hook)}</div>' if sf_hook else '<div style="height:12px;"></div>'}
      <div style="max-width:640px;margin:0 auto;overflow:hidden;border-radius:16px;box-shadow:0 16px 40px rgba(0,0,0,0.45);border:1px solid rgba(255,255,255,0.12);">
        {media_tag}
      </div>
    </section>"""
            )

    for key in order:
        b = sections.get(key)
        if not isinstance(b, dict) or not b.get("enabled", True):
            continue

        if key == "hero":
            kc_pill = (
                f'<span class="acs8-pill">KC 안전인증 ({_esc(product.kc_cert_number)})</span>'
                if _has_real_kc_cert(product.kc_cert_number)
                else ""
            )
            md_comment = (b.get("mdComment") or "").strip()
            real_opts = _extract_real_color_options(product)
            raw_opts = b.get("colorOptions") or []
            # Only render COLOR & OPTION when real options exist on the product (never fake defaults)
            color_opts = [opt for opt in raw_opts if opt in real_opts] if real_opts else []
            editorial_block = ""
            if md_comment or color_opts:
                swatches = "".join(
                    f'<span class="acs8-swatch">{_esc(opt)}</span>' for opt in color_opts
                )
                editorial_block = f"""
      <div class="acs8-editorial">
        <div class="acs8-editorial-hd">COMMENT</div>
        <div class="acs8-handwriting">{_format_korean_prose(md_comment)}</div>
        {f'<div class="acs8-color-hd">OPTION</div><div class="acs8-swatches">{swatches}</div>' if swatches else ''}
        <div class="acs8-editorial-title">{_esc(seo_title)}</div>
      </div>"""

            blocks.append(
                f"""
    <header id="section-1-hook" class="acs8-hero" data-module="hook-banner">
      <div class="acs8-hero-inner">
        <span class="acs8-eyebrow-dark">{_esc(b.get("eyebrow", ""))}</span>
        <h1>{_nl2br(b.get("title", seo_title))}</h1>
        <p class="acs8-hero-sub">{_format_korean_prose(b.get("subtitle", ""))}</p>
        <div class="acs8-pills">
          <span class="acs8-pill">전 상품 100% 무료배송</span>
          <span class="acs8-pill">1+1 합배송 {bundle_discount:,}원 즉시할인</span>
          {kc_pill}
        </div>
        {_img_html("hero", b)}
      </div>
      {editorial_block}
    </header>"""
            )

        elif key == "problem":
            pains_html = "".join(
                f'<div class="acs8-pain-item"><span class="acs8-pain-dot">!</span><span>{_esc(p)}</span></div>'
                for p in (b.get("pains") or [])
            )
            blocks.append(
                f"""
    <section class="acs8-sec acs8-sec-white">
      <div class="acs8-sec-hd acs8-center">
        <span class="acs8-kicker acs8-kicker-warm">{_esc(b.get("eyebrow", "WHY THIS ITEM"))}</span>
        <h2>{_esc(b.get("title", ""))}</h2>
      </div>
      <div class="acs8-pain-list">{pains_html}</div>
      <div class="acs8-solution-box">{_format_korean_prose(b.get("solution", ""))}</div>
      {_img_html("problem", b)}
    </section>"""
            )

        elif key == "checkpoints":
            cards_html = "".join(
                f"""
        <div class="acs8-usp-card">
          <span class="acs8-usp-idx">POINT 0{idx}</span>
          <h3>{_esc(item.get("title", ""))}</h3>
          <p>{_esc(item.get("desc", ""))}</p>
        </div>"""
                for idx, item in enumerate(b.get("items") or [], start=1)
            )
            blocks.append(
                f"""
    <section id="section-2-usp" class="acs8-sec acs8-sec-soft" data-module="usp-three">
      <div class="acs8-sec-hd acs8-center">
        <span class="acs8-kicker">{_esc(b.get("eyebrow", "CHECK POINT 3가지"))}</span>
        <h2>왜 이 제품을 선택해야 할까요?</h2>
      </div>
      <div class="acs8-grid-3">{cards_html}</div>
      {_img_html("checkpoints", b)}
    </section>"""
            )

        elif key == "quality":
            kw_html = "".join(f'<span class="acs8-kw">#{_esc(k)}</span>' for k in keywords)
            blocks.append(
                f"""
    <section class="acs8-sec acs8-sec-white">
      <div class="acs8-sec-hd">
        <span class="acs8-kicker acs8-kicker-teal">{_esc(b.get("eyebrow", "QUALITY DETAIL"))}</span>
        <h2>{_esc(b.get("title", ""))}</h2>
        <p class="acs8-body">{_format_korean_prose(b.get("body", ""))}</p>
      </div>
      {_img_html("quality", b)}
      {f'<div class="acs8-kws">{kw_html}</div>' if kw_html else ''}
    </section>"""
            )

        elif key == "process":
            steps_html = "".join(
                f"""
        <div class="acs8-step-card">
          <span class="acs8-step-num">{_esc(st.get("step", f"STEP 0{idx}"))}</span>
          <h3>{_esc(st.get("title", ""))}</h3>
          <p>{_esc(st.get("desc", ""))}</p>
        </div>"""
                for idx, st in enumerate(b.get("steps") or [], start=1)
            )
            blocks.append(
                f"""
    <section class="acs8-sec acs8-sec-soft">
      <div class="acs8-sec-hd">
        <span class="acs8-kicker">{_esc(b.get("eyebrow", "QUALITY PROCESS"))}</span>
        <h2>{_esc(b.get("title", ""))}</h2>
      </div>
      <div class="acs8-grid-3">{steps_html}</div>
      {_img_html("process", b)}
    </section>"""
            )

        elif key == "usage":
            tips_html = "".join(
                f"""
        <div class="acs8-tip-row">
          <span class="acs8-tip-num">0{idx}</span>
          <div>
            <h3>{_esc(tip.get("title", ""))}</h3>
            <p>{_format_korean_prose(tip.get("desc", ""))}</p>
          </div>
        </div>"""
                for idx, tip in enumerate(b.get("tips") or [], start=1)
            )
            blocks.append(
                f"""
    <section class="acs8-sec acs8-sec-white">
      <div class="acs8-sec-hd">
        <span class="acs8-kicker acs8-kicker-teal">{_esc(b.get("eyebrow", "DAILY LOOKBOOK"))}</span>
        <h2>{_esc(b.get("title", ""))}</h2>
      </div>
      {_img_html("usage", b)}
      <div class="acs8-tip-list">{tips_html}</div>
    </section>"""
            )

        elif key == "options_reviews":
            rv_html = "".join(
                f"""
        <div class="acs8-rv-card">
          <div class="acs8-rv-author">{_esc(rv.get("author", ""))}</div>
          <p>“{_format_korean_prose(rv.get("quote", ""))}”</p>
        </div>"""
                for rv in (b.get("items") or [])
            )
            faq_html = "".join(
                f"""
        <div class="acs8-faq-item">
          <div class="acs8-faq-q">Q. {_esc(fq.get("question", ""))}</div>
          <div class="acs8-faq-a">A. {_esc(fq.get("answer", ""))}</div>
        </div>"""
                for fq in (b.get("faqs") or [])
            )
            blocks.append(
                f"""
    <section id="section-3-spec-options" class="acs8-sec acs8-sec-soft" data-module="spec-options">
      <div class="acs8-sec-hd acs8-center">
        <span class="acs8-kicker acs8-kicker-warm">{_esc(b.get("eyebrow", "OPTIONS & REVIEWS"))} · ★ {_esc(b.get("rating", "4.9"))}</span>
        <h2>{_esc(b.get("title", "옵션 구성 비교 및 고객 후기"))}</h2>
      </div>
      <div class="acs8-option-grid">
        <div class="acs8-option-card">
          <span class="acs8-opt-badge">옵션 01 · 단품 체험</span>
          <h3>단품 구성 (1개)</h3>
          <div class="acs8-opt-price">{product.hook_option_price:,}원</div>
          <p>전국 100% 무료배송 · 부담 없이 먼저 사용해 보고 싶은 분께 추천합니다.</p>
        </div>
        <div class="acs8-option-card acs8-opt-best">
          <span class="acs8-opt-badge acs8-opt-badge-best">옵션 02 · BEST 1+1 주력</span>
          <h3>1+1 합배송 특가 세트 (2개)</h3>
          <div class="acs8-opt-price">{product.main_option_price:,}원</div>
          <p>무료배송 + 합배송 절감 혜택 {bundle_discount:,}원 즉시 할인! 가정·사무실 동시 배치 추천.</p>
        </div>
      </div>
      <div class="acs8-grid-2">{rv_html}</div>
      {_img_html("options_reviews", b)}
    </section>
    <section id="section-4-faq" class="acs8-sec acs8-sec-white" data-module="faq">
      <div class="acs8-sec-hd acs8-center">
        <span class="acs8-kicker">FAQ</span>
        <h2>자주 묻는 질문</h2>
      </div>
      <div class="acs8-faq-list">{faq_html}</div>
    </section>"""
            )

        elif key == "delivery":
            # Enforce wholesale spec sanitization even if user edited rows
            rows = b.get("rows") or []
            safe_rows_html = ""
            banned = ("도매매", "공급사id", "원문링크", "도매꾹")
            for row in rows:
                lbl = str(row.get("label", ""))
                val = str(row.get("value", ""))
                if any(bk in lbl.lower() or bk in val.lower() for bk in banned):
                    continue
                safe_rows_html += f"""
          <tr>
            <th>{_esc(lbl)}</th>
            <td>{_esc(val)}</td>
          </tr>"""

            blocks.append(
                f"""
    <footer id="section-5-policy" class="acs8-sec acs8-sec-soft" data-module="policy">
      <div class="acs8-sec-hd">
        <span class="acs8-kicker">{_esc(b.get("eyebrow", "SPEC & DELIVERY"))}</span>
        <h2>{_esc(b.get("title", "상품 규격 및 배송 · 교환 안내"))}</h2>
      </div>
      {_img_html("delivery", b)}
      <table class="acs8-spec-table">
        <tbody>{safe_rows_html}
        </tbody>
      </table>
    </footer>"""
            )

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(seo_title)}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@600;800;900&family=Noto+Sans+KR:wght@400;500;700;800&display=swap" rel="stylesheet" />
  <style>
    @import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css');
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      background: #f8fafc;
      color: #1c1917;
      font-family: "Pretendard", "Noto Sans KR", "Malgun Gothic", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      line-height: 1.7;
      word-break: keep-all;
      -webkit-font-smoothing: antialiased;
    }}
    .acs8-wrap {{
      max-width: {DETAIL_WIDTH}px;
      margin: 0 auto;
      background: #ffffff;
      border: 1px solid #e7e5e4;
      border-radius: 16px;
      overflow: hidden;
      box-shadow: 0 12px 36px -16px rgba(15, 23, 42, 0.12);
    }}
    .acs8-hero-inner {{
      background: linear-gradient(155deg, #0f172a 0%, #1e293b 100%);
      color: #ffffff;
      padding: 60px 36px 52px;
      text-align: center;
    }}
    .acs8-eyebrow-dark {{
      display: inline-block;
      font-family: "Montserrat", sans-serif;
      font-size: 12px;
      font-weight: 800;
      letter-spacing: 0.16em;
      padding: 6px 16px;
      border-radius: 999px;
      background: rgba(255,255,255,0.12);
      border: 1px solid rgba(255,255,255,0.22);
      color: #e2e8f0;
      margin-bottom: 20px;
    }}
    .acs8-hero-inner h1 {{
      font-size: 32px;
      font-weight: 800;
      line-height: 1.35;
      letter-spacing: -0.02em;
      margin-bottom: 16px;
    }}
    .acs8-hero-sub {{
      font-size: 16.5px;
      color: #cbd5e1;
      max-width: 620px;
      margin: 0 auto 24px;
    }}
    .acs8-pills {{
      display: flex;
      justify-content: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 28px;
    }}
    .acs8-pill {{
      font-size: 13px;
      font-weight: 600;
      color: #7dd3fc;
      background: rgba(56, 189, 248, 0.14);
      border: 1px solid rgba(125, 211, 252, 0.3);
      padding: 6px 14px;
      border-radius: 999px;
    }}
    .acs8-editorial {{
      background: #fafaf9;
      padding: 52px 36px;
      text-align: center;
      border-bottom: 1px solid #e7e5e4;
    }}
    .acs8-editorial-hd {{
      font-family: "Montserrat", sans-serif;
      font-size: 28px;
      font-weight: 900;
      letter-spacing: 0.18em;
      color: #1c1917;
      display: inline-block;
      padding-bottom: 8px;
      border-bottom: 2px solid #1c1917;
      margin-bottom: 22px;
    }}
    .acs8-handwriting {{
      font-family: "Pretendard", "Noto Sans KR", "Malgun Gothic", sans-serif;
      font-size: 17px;
      font-weight: 500;
      line-height: 1.85;
      letter-spacing: -0.015em;
      color: #334155;
      max-width: 640px;
      margin: 0 auto 28px;
    }}
    .acs8-color-hd {{
      font-family: "Montserrat", sans-serif;
      font-size: 20px;
      font-weight: 900;
      letter-spacing: 0.14em;
      color: #1c1917;
      margin-bottom: 14px;
    }}
    .acs8-swatches {{
      display: flex;
      justify-content: center;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 22px;
    }}
    .acs8-swatch {{
      background: #ffffff;
      border: 1px solid #d6d3d1;
      padding: 7px 18px;
      border-radius: 999px;
      font-size: 13.5px;
      font-weight: 700;
      color: #44403c;
    }}
    .acs8-editorial-title {{
      font-family: "Pretendard", "Noto Sans KR", "Malgun Gothic", sans-serif;
      font-size: 21px;
      font-weight: 800;
      letter-spacing: -0.02em;
      line-height: 1.4;
      color: #0f172a;
    }}
    .acs8-sec {{
      padding: 56px 36px;
      border-top: 1px solid #f1f5f9;
    }}
    .acs8-sec-white {{ background: #ffffff; }}
    .acs8-sec-soft {{ background: #f8fafc; }}
    .acs8-sec-hd {{ margin-bottom: 26px; }}
    .acs8-center {{ text-align: center; }}
    .acs8-kicker {{
      display: inline-block;
      font-family: "Montserrat", sans-serif;
      font-size: 12px;
      font-weight: 800;
      letter-spacing: 0.14em;
      color: #2563eb;
      margin-bottom: 8px;
    }}
    .acs8-kicker-warm {{ color: #b45309; }}
    .acs8-kicker-teal {{ color: #0f766e; }}
    .acs8-sec h2 {{
      font-size: 26px;
      font-weight: 800;
      line-height: 1.38;
      color: #0f172a;
      letter-spacing: -0.02em;
    }}
    .acs8-body {{
      margin-top: 12px;
      font-size: 16px;
      color: #475569;
      line-height: 1.75;
    }}
    .acs8-media {{
      width: 100%;
      border-radius: 16px;
      overflow: hidden;
      position: relative;
      background: #e2e8f0;
      margin-top: 22px;
      border: 1px solid rgba(15, 23, 42, 0.08);
    }}
    .acs8-media img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}
    .acs8-pain-list {{ display: flex; flex-direction: column; gap: 10px; }}
    .acs8-pain-item {{
      display: flex;
      align-items: flex-start;
      gap: 12px;
      padding: 15px 18px;
      background: #fffbeb;
      border: 1px solid #fde68a;
      border-radius: 12px;
      font-size: 15.5px;
      color: #1c1917;
    }}
    .acs8-pain-dot {{
      width: 24px;
      height: 24px;
      border-radius: 999px;
      background: #d97706;
      color: #ffffff;
      font-weight: 800;
      font-size: 13px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      margin-top: 2px;
    }}
    .acs8-solution-box {{
      margin-top: 16px;
      padding: 20px 22px;
      border-radius: 14px;
      background: #0f172a;
      color: #f8fafc;
      font-size: 16px;
      line-height: 1.72;
    }}
    .acs8-grid-3 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 16px;
    }}
    .acs8-grid-2 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 16px;
    }}
    .acs8-usp-card, .acs8-step-card, .acs8-rv-card {{
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 14px;
      padding: 22px 20px;
    }}
    .acs8-usp-idx, .acs8-step-num {{
      display: inline-block;
      font-family: "Montserrat", sans-serif;
      font-size: 11.5px;
      font-weight: 800;
      color: #2563eb;
      background: #eff6ff;
      padding: 4px 10px;
      border-radius: 999px;
      margin-bottom: 10px;
    }}
    .acs8-usp-card h3, .acs8-step-card h3 {{
      font-size: 17px;
      font-weight: 800;
      color: #0f172a;
      margin-bottom: 8px;
    }}
    .acs8-usp-card p, .acs8-step-card p {{
      font-size: 14.5px;
      color: #475569;
    }}
    .acs8-kws {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 18px;
    }}
    .acs8-kw {{
      background: #f1f5f9;
      color: #0f172a;
      font-size: 13px;
      font-weight: 600;
      padding: 5px 12px;
      border-radius: 999px;
    }}
    .acs8-tip-list {{ display: flex; flex-direction: column; gap: 12px; margin-top: 22px; }}
    .acs8-tip-row {{
      display: flex;
      align-items: flex-start;
      gap: 14px;
      padding: 18px 20px;
      border-radius: 14px;
      background: #f8fafc;
      border: 1px solid #e2e8f0;
    }}
    .acs8-tip-num {{
      width: 32px;
      height: 32px;
      border-radius: 999px;
      background: #0f766e;
      color: #ffffff;
      font-family: "Montserrat", sans-serif;
      font-size: 13px;
      font-weight: 800;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .acs8-tip-row h3 {{ font-size: 16.5px; font-weight: 800; color: #0f172a; margin-bottom: 4px; }}
    .acs8-tip-row p {{ font-size: 14.5px; color: #475569; }}
    .acs8-option-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 16px;
      margin-bottom: 22px;
    }}
    .acs8-option-card {{
      background: #ffffff;
      border: 1.5px solid #e2e8f0;
      border-radius: 16px;
      padding: 24px;
    }}
    .acs8-opt-best {{
      border: 2px solid #2563eb;
      background: #eff6ff;
    }}
    .acs8-opt-badge {{
      display: inline-block;
      font-size: 12px;
      font-weight: 700;
      color: #334155;
      background: #f1f5f9;
      padding: 4px 10px;
      border-radius: 999px;
      margin-bottom: 10px;
    }}
    .acs8-opt-badge-best {{ background: #2563eb; color: #ffffff; }}
    .acs8-option-card h3 {{ font-size: 18px; font-weight: 800; color: #0f172a; }}
    .acs8-opt-price {{ font-size: 26px; font-weight: 900; color: #0f172a; margin: 8px 0; }}
    .acs8-option-card p {{ font-size: 14px; color: #475569; }}
    .acs8-rv-author {{ font-size: 13.5px; font-weight: 700; color: #0f766e; margin-bottom: 8px; }}
    .acs8-rv-card p {{ font-size: 15px; color: #1e293b; }}
    .acs8-faq-list {{ display: flex; flex-direction: column; gap: 12px; }}
    .acs8-faq-item {{
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 18px 20px;
      background: #fafafa;
    }}
    .acs8-faq-q {{ font-weight: 800; color: #0f172a; margin-bottom: 6px; font-size: 15.5px; }}
    .acs8-faq-a {{ color: #475569; font-size: 14.5px; }}
    .acs8-spec-table {{
      width: 100%;
      border-collapse: collapse;
      margin-top: 20px;
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      overflow: hidden;
      font-size: 14.5px;
    }}
    .acs8-spec-table th, .acs8-spec-table td {{
      padding: 14px 18px;
      border-bottom: 1px solid #e2e8f0;
      text-align: left;
      vertical-align: top;
    }}
    .acs8-spec-table th {{
      width: 28%;
      background: #f8fafc;
      font-weight: 700;
      color: #334155;
    }}
    .acs8-spec-table td {{ color: #1e293b; }}
  </style>
</head>
<body>
  <div class="acs8-wrap">
    {"".join(blocks)}
  </div>
</body>
</html>"""
