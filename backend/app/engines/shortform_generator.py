"""Drama-Style Live-Action Product Shortform Auto-Generator (shortform_generator.py).

Generates a genuine movie/K-drama-style live-action shortform MP4 video (NEVER a photo slideshow)
plus a SmartStore top-of-detail-page animated GIF extracted directly from the generated film.

Pipeline:
1. AI Drama Scenario & Subtitle Planning (curiosity-driven everyday micro-drama where the real
   product naturally solves a moment—NOT a hard-sell ad). Supports user-edited scenario & subtitles!
2. Product-Anchored Cinematic Opening Frame: Uses the actual selling product photo (reflecting
   real shape/color/packaging) to compose a photorealistic Korean drama opening keyframe.
3. Real Live-Action Video Generation (OpenRouter `/api/v1/videos`: Seedance 2.5 Flash /
   Gemini Omni 1.2 Flash / Veo 3.1 Lite; fallback: direct Gemini Omni 1.2 Flash).
4. Extract real video frames via ffmpeg (`imageio-ffmpeg` or system `ffmpeg`) + burn crisp Korean
   drama subtitles into a SmartStore-ready animated GIF (`< 6MB`) for permanent Naver CDN upload
   at the top of `detailContent`, while preserving the full `.mp4` film with native audio.

Strict Anti-Slideshow & Fail-Safe Policy:
- NEVER falls back to static photo slideshows.
- If real AI video generation fails, raises `ShortformGenerationError` with a clear Korean
  explanation so SmartStore live publishing is strictly held (`FAILED_HOLD`).
"""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any
import urllib.request

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.adapters.openrouter import (
    is_openrouter_key,
    openrouter_chat_completion,
    openrouter_generate_image,
    openrouter_generate_video,
)
from app.config import WORKSPACE_ROOT, get_settings
from app.db.models import Product

GENERATED_DIR = WORKSPACE_ROOT / "frontend" / "public" / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)


class ShortformGenerationError(RuntimeError):
    """Raised when real drama shortform video generation fails and SmartStore live MUST be held."""


@dataclass
class DramaScene:
    scene_no: int
    time_range: str
    korean_subtitle: str
    narration: str
    visual_prompt_en: str


@dataclass
class DramaShortformResult:
    drama_title: str
    curiosity_line: str
    scenario_summary: str
    hook_0_3s: str
    body_3_12s: str
    cta_12_15s: str
    scenes: list[dict[str, Any]] = field(default_factory=list)
    engine: str = ""
    gif_url: str = ""
    gif_local_path: str = ""
    video_url: str = ""
    video_local_path: str = ""
    first_frame_url: str = ""
    width: int = 540
    height: int = 960
    duration_seconds: int = 8

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_slug(code: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]+", "_", (code or "item").strip())[:48] or "item"


def _resolve_ffmpeg_binary() -> str | None:
    """Locate ffmpeg from system PATH or bundled imageio-ffmpeg wheel."""
    sys_bin = shutil.which("ffmpeg")
    if sys_bin:
        return sys_bin
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    return None


def _load_korean_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\malgunbd.ttf",
            r"C:\Windows\Fonts\NanumGothicBold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\malgun.ttf",
            r"C:\Windows\Fonts\NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        ]
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _load_product_reference_image(
    product: Product,
    extra_urls: list[str] | None = None,
) -> tuple[bytes, str] | None:
    """Load the actual selling product photo (reflecting real shape/color/packaging)."""
    urls: list[str] = []
    for u in [*(product.image_urls or []), *(extra_urls or [])]:
        if u and u not in urls:
            urls.append(u)

    for url in urls:
        try:
            if url.startswith("data:"):
                m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", url, re.DOTALL)
                if m:
                    return base64.b64decode(m.group(2)), m.group(1)
            elif url.startswith(("/generated/", "/products/")):
                clean = url.split("?", 1)[0].lstrip("/")
                lp = WORKSPACE_ROOT / "frontend" / "public" / clean
                if lp.exists():
                    mime = "image/png" if lp.suffix.lower() == ".png" else "image/jpeg"
                    return lp.read_bytes(), mime
            elif url.startswith(("http://", "https://")):
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                )
                with urllib.request.urlopen(req, timeout=12) as resp:
                    ctype = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
                    if not ctype.startswith("image/"):
                        ctype = "image/jpeg"
                    data = resp.read()
                    if data:
                        return data, ctype
        except Exception:
            continue
    return None


def _parse_json_block(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"```json\s*", "", raw or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"```\s*", "", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("드라마 시나리오 JSON 형식을 파싱할 수 없습니다.")
    return json.loads(cleaned[start : end + 1])


def _build_default_drama_scenario(product: Product) -> dict[str, Any]:
    """Domain-aware curiosity-inducing K-drama micro-story template."""
    name = (product.product_name or "생활용품").strip()
    lower = name.lower()

    if any(k in lower for k in ["센서", "무드등", "야간등", "수유등", "취침등"]):
        title = "새벽 3시, 불 안 켜고도 집안이 영화 같아진 이유"
        curiosity = "“어? 방금 발 내디뎠는데 저 은은한 주황빛 뭐야?”"
        summary = (
            "새벽에 화장실 가려다 눈부신 형광등 때문에 잠이 확 깨던 주인공. "
            "침대 옆 복도에 붙여둔 작은 무드등이 발걸음을 감지해 따뜻한 주황빛으로 스르르 켜지고, "
            "그 장면을 본 가족/연인이 호기심에 '그거 어디서 샀어?'라고 묻는 감성 미니 드라마."
        )
        scenes = [
            DramaScene(
                1,
                "0~2초",
                "새벽 3시, 눈부신 형광등 켜기 싫어 어둠 속을 더듬던 밤...",
                "잠에서 깨 침대 밖으로 발을 내딛는 주인공, 어두운 복도",
                "Cinematic K-drama night scene in a cozy modern Korean bedroom hallway. A young Korean person steps quietly out of bed into a dim dark corridor at 3 AM, squinting sleepily. Moody blue moonlight, shallow depth of field, 35mm film cinematography.",
            ),
            DramaScene(
                2,
                "2~5초",
                "발걸음이 닿자마자 스르르 켜지는 따뜻한 주황빛",
                "벽면/협탁에 자연스럽게 설치된 실제 상품이 움직임을 감지해 은은하게 점등",
                f"Smooth cinematic tracking shot: as the person walks past, the exact warm amber sensor night light shown in the reference image ({name}) automatically illuminates with a soft golden-orange glow along the wall and floor, casting a cozy film-like ambiance.",
            ),
            DramaScene(
                3,
                "5~7초",
                "“어? 방금 자동으로 켜진 저 무드등 뭐야? 너무 예쁘다”",
                "거실에서 보던 가족/연인이 은은한 조명에 반해 가까이 다가오는 순간",
                f"Warm K-drama over-the-shoulder close-up: a partner steps into the soft amber light, smiling with genuine curiosity while admiring the exact small glowing lamp ({name}) mounted cleanly without wires.",
            ),
            DramaScene(
                4,
                "7~8초",
                "작은 불빛 하나로 밤의 온도가 달라졌다 ✨",
                "은은한 주황빛 아래 평온하게 미소 짓는 영화 같은 엔딩",
                f"Cinematic K-drama closing shot bathed in warm golden-orange light from the exact lamp ({name}), peaceful Korean apartment hallway atmosphere, gentle camera pull-back, warm bokeh.",
            ),
        ]
    elif any(k in lower for k in ["다이어리", "속지", "노트", "달력", "플래너"]):
        title = "회의 끝난 뒤 동료가 자꾸 물어본 그 다이어리"
        curiosity = "“어? 그 속지 구성 너무 깔끔한데 어디서 샀어?”"
        summary = (
            "월요일 아침 메모지가 뒤엉켜 정신없던 주인공이 가방에서 자연스럽게 실제 다이어리를 꺼내 펼치자, "
            "옆자리 동료가 깔끔한 레이아웃에 호기심을 보이며 어디서 샀는지 물어보는 오피스 미니 드라마."
        )
        scenes = [
            DramaScene(
                1,
                "0~2초",
                "일정은 쌓이는데 자꾸 꼬이던 월요일 아침...",
                "카페 테이블에 메모지가 흩어져 한숨 쉬는 직장인",
                "Cinematic K-drama morning in a sunlit Korean cafe. A young Korean office worker looks overwhelmed by scattered sticky notes on a warm wood table. 35mm film aesthetic.",
            ),
            DramaScene(
                2,
                "2~5초",
                "가방에서 자연스럽게 꺼낸 오늘의 비밀 아이템",
                "실제 상품 패키지에서 꺼내 테이블 위에 펼치는 장면",
                f"Smooth cinema medium shot of the protagonist calmly opening the exact product shown in the reference image ({name}) with its real shape and packaging on the desk, writing smoothly.",
            ),
            DramaScene(
                3,
                "5~7초",
                "“어? 그거 구성 진짜 깔끔하다, 어디 거야?”",
                "옆자리 동료가 호기심 가득한 눈빛으로 다가오는 순간",
                f"Warm close-up K-drama shot of the exact product ({name}) in real use while a coworker leans over curiously admiring the neat pages.",
            ),
            DramaScene(
                4,
                "7~8초",
                "하루가 정리되니까 표정부터 달라지네 ✨",
                "여유롭게 커피를 마시며 미소 짓는 엔딩",
                f"Warm cinematic K-drama closing shot, the protagonist smiling beside coffee and the exact product ({name}) in golden sunlight.",
            ),
        ]
    elif any(k in lower for k in ["빨래", "건조대", "옷걸이", "행거", "세탁"]):
        title = "좁은 원룸 친구 집 보고 깜짝 놀란 이유"
        curiosity = "“아니 속옷이랑 양말을 이렇게 깔끔하게 말린다고?”"
        summary = (
            "좁은 베란다에서 빨래 널 자리가 부족해 고민하던 자취생이 실제 건조대를 툭 걸어 한 번에 정리하자, "
            "놀러 온 친구가 감탄하며 정보를 물어보는 생활 공감 미니 드라마."
        )
        scenes = [
            DramaScene(
                1,
                "0~2초",
                "빨래 널 때마다 자리 부족해서 스트레스받던 날...",
                "좁은 베란다에서 빨래 바구니를 들고 고민하는 자취생",
                "Cinematic K-drama slice-of-life shot in a bright Korean apartment balcony. A young Korean adult holds a laundry basket looking puzzled at tight drying space.",
            ),
            DramaScene(
                2,
                "2~5초",
                "툭 걸기만 했는데 공간이 두 배로 넓어졌다",
                "실제 상품과 동일한 건조대를 자연스럽게 거는 장면",
                f"Smooth cinematic medium shot of a Korean person effortlessly hanging garments on the exact product shown in the reference image ({name}) in sunlit Korean apartment air.",
            ),
            DramaScene(
                3,
                "5~7초",
                "“어? 이거 생각보다 엄청 탄탄하네, 링크 좀!”",
                "놀러 온 친구가 깔끔한 정리에 감탄하는 컷",
                f"Close-up cinematic lifestyle shot of the exact product ({name}) swaying gently in sunlight as a visiting friend looks amazed.",
            ),
            DramaScene(
                4,
                "7~8초",
                "작은 도구 하나로 집안 분위기가 달라지는 순간",
                "햇살 아래 깔끔하게 정리된 공간을 보며 만족하는 엔딩",
                f"Warm sunlit Korean apartment closing shot with the exact product ({name}) neatly hung in breezy daylight.",
            ),
        ]
    else:
        title = "집에 놀러 온 친구가 바로 검색해 본 아이템"
        curiosity = "“어? 그거 뭐야, 나도 하나 사고 싶은데!”"
        summary = (
            "평범한 일상 속 사소한 불편함을 겪던 주인공이 자연스럽게 실제 상품을 꺼내 사용하는 순간, "
            "옆에 있던 친구가 호기심을 느끼며 자연스럽게 물어보는 감성 드라마 숏폼."
        )
        scenes = [
            DramaScene(
                1,
                "0~2초",
                "매일 겪던 사소한 불편함, 그냥 참고 계셨나요?",
                "일상 속에서 살짝 불편함을 느끼는 자연스러운 도입",
                "Cinematic K-drama everyday lifestyle opening in a modern cozy Korean home. A young Korean adult pauses with a relatable moment of minor daily inconvenience, natural window lighting.",
            ),
            DramaScene(
                2,
                "2~5초",
                "자연스럽게 꺼내 쓰기 시작하는 바로 그 순간",
                "실제 상품과 포장이 자연스럽게 등장해 사용하는 모습",
                f"Smooth cinema medium shot of the Korean protagonist naturally using the exact product shown in the reference image ({name}) with its real design and packaging details in a warm modern Korean room.",
            ),
            DramaScene(
                3,
                "5~7초",
                "“어? 그거 뭐야? 생각보다 훨씬 편해 보이는데!”",
                "옆에서 지켜보던 친구가 궁금해하며 다가오는 반전 컷",
                f"Close-up cinematic K-drama shot of the exact product ({name}) in real human hands while a companion leans in with genuine curiosity and admiration.",
            ),
            DramaScene(
                4,
                "7~8초",
                "한 번 써보면 왜 찾는지 바로 알게 되는 일상템 ✨",
                "만족스러운 미소와 함께 공간에 어우러진 엔딩",
                f"Warm cinematic K-drama closing shot with the exact product ({name}) harmoniously placed in a stylish Korean home, gentle camera pull-back.",
            ),
        ]

    return {
        "drama_title": title,
        "curiosity_line": curiosity,
        "scenario_summary": summary,
        "hook_0_3s": scenes[0].korean_subtitle,
        "body_3_12s": f"{scenes[1].korean_subtitle} → {scenes[2].korean_subtitle}",
        "cta_12_15s": scenes[3].korean_subtitle,
        "scenes": [asdict(s) for s in scenes],
    }


def generate_drama_scenario(
    product: Product,
    ref_image_bytes: bytes | None = None,
    ref_mime: str = "image/jpeg",
    api_key: str | None = None,
    user_concept: str | None = None,
    custom_subtitles: list[str] | None = None,
    custom_title: str | None = None,
) -> dict[str, Any]:
    """Generate (or refine from user scenario/subtitles) a 4-beat K-drama film scenario."""
    settings = get_settings()
    custom_block = ""
    if user_concept and user_concept.strip():
        custom_block += f"\n- 사용자 지정 시나리오/연출 방향 (반드시 최우선 반영): {user_concept.strip()}"
    if custom_subtitles and any(s.strip() for s in custom_subtitles):
        custom_block += f"\n- 사용자 지정 자막 목록 (가능한 그대로 반영): {json.dumps([s.strip() for s in custom_subtitles if s.strip()], ensure_ascii=False)}"
    if custom_title and custom_title.strip():
        custom_block += f"\n- 사용자 지정 제목: {custom_title.strip()}"

    prompt = "\n".join(
        [
            "당신은 한국 단편 영화·웹드라마 감독 겸 커머스 숏폼 시나리오 작가입니다.",
            "절대 '할인합니다! 지금 구매하세요!' 같은 뻔한 광고나 사진 슬라이드 느낌을 쓰지 마세요.",
            "시청자가 영화·드라마 한 장면을 보는 것처럼 몰입하다가, 시나리오 안에 자연스럽게 등장한 실제 상품(첨부 사진의 실물 외형·색상·포장)을 보고 '어? 저거 뭐지? 나도 사고 싶다'고 궁금해지게 만드는 4비트 연속 원테이크/드라마 시나리오 JSON을 작성하세요.",
            f"- 상품명: {product.product_name}",
            f"- 카테고리: {product.category}",
            f"- 판매가: 단품 {product.hook_option_price:,}원 / 1+1 {product.main_option_price:,}원",
            custom_block,
            "반드시 아래 순수 JSON만 출력하세요:",
            "{",
            '  "drama_title": "영화/드라마 같은 숏폼 제목 (24자 이내, 광고 문구 금지)",',
            '  "curiosity_line": "시청자 호기심을 자극하는 드라마 대사 1줄 (따옴표 포함)",',
            '  "scenario_summary": "전체 드라마 줄거리 및 연출 요약 (한국어 2~3문장, 사용자가 읽고 수정하기 쉽게)",',
            '  "hook_0_3s": "0~2초 오프닝 자막",',
            '  "body_3_12s": "2~6초 상품 자연 등장 및 호기심 순간 요약",',
            '  "cta_12_15s": "6~8초 여운 엔딩 자막",',
            '  "scenes": [',
            '    {"scene_no": 1, "time_range": "0~2초", "korean_subtitle": "짧은 드라마 자막(20자 이내)", "narration": "장면 행동 묘사", "visual_prompt_en": "English cinema camera & acting beat 1 (NO text/watermark)"},',
            '    {"scene_no": 2, "time_range": "2~5초", "korean_subtitle": "짧은 드라마 자막(20자 이내)", "narration": "장면 행동 묘사", "visual_prompt_en": "English cinema beat 2: exact product from reference image naturally appearing & working in real Korean lifestyle"},',
            '    {"scene_no": 3, "time_range": "5~7초", "korean_subtitle": "짧은 드라마 자막(20자 이내)", "narration": "장면 행동 묘사", "visual_prompt_en": "English cinema beat 3: close-up & companion curious reaction to the exact product"},',
            '    {"scene_no": 4, "time_range": "7~8초", "korean_subtitle": "짧은 드라마 자막(20자 이내)", "narration": "장면 행동 묘사", "visual_prompt_en": "English warm K-drama closing beat with the exact product"}',
            "  ]",
            "}",
        ]
    )

    ref_data_uri = (
        f"data:{ref_mime};base64,{base64.b64encode(ref_image_bytes).decode('ascii')}"
        if ref_image_bytes
        else None
    )

    parsed: dict[str, Any] | None = None
    or_key = (api_key if is_openrouter_key(api_key) else settings.openrouter_api_key).strip()
    if or_key:
        try:
            raw, _ = openrouter_chat_completion(
                api_key=or_key,
                prompt=prompt,
                image_data_uri=ref_data_uri,
                json_mode=True,
                timeout=35,
            )
            cand = _parse_json_block(raw)
            if isinstance(cand.get("scenes"), list) and len(cand["scenes"]) >= 4:
                parsed = cand
        except Exception:
            pass

    if parsed is None:
        gem_key = (
            api_key if (api_key and not is_openrouter_key(api_key)) else settings.gemini_api_key
        ).strip()
        if gem_key:
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=gem_key)
                contents: list[Any] = [prompt]
                if ref_image_bytes:
                    contents.append(types.Part.from_bytes(data=ref_image_bytes, mime_type=ref_mime))
                resp = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=contents,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
                if resp.text:
                    cand = _parse_json_block(resp.text)
                    if isinstance(cand.get("scenes"), list) and len(cand["scenes"]) >= 4:
                        parsed = cand
            except Exception:
                pass

    if parsed is None:
        parsed = _build_default_drama_scenario(product)

    # Apply explicit user title/scenario/subtitles overrides verbatim
    if custom_title and custom_title.strip():
        parsed["drama_title"] = custom_title.strip()
    if user_concept and user_concept.strip():
        parsed["scenario_summary"] = user_concept.strip()
    if custom_subtitles:
        clean_subs = [s.strip() for s in custom_subtitles if s is not None]
        for idx, sub in enumerate(clean_subs[:4]):
            if sub and idx < len(parsed["scenes"]):
                parsed["scenes"][idx]["korean_subtitle"] = sub
        if parsed["scenes"]:
            parsed["hook_0_3s"] = parsed["scenes"][0].get("korean_subtitle") or parsed.get("hook_0_3s", "")
            if len(parsed["scenes"]) >= 3:
                parsed["body_3_12s"] = (
                    f"{parsed['scenes'][1].get('korean_subtitle', '')} → "
                    f"{parsed['scenes'][2].get('korean_subtitle', '')}"
                ).strip(" →")
            if len(parsed["scenes"]) >= 4:
                parsed["cta_12_15s"] = parsed["scenes"][3].get("korean_subtitle") or parsed.get("cta_12_15s", "")

    return parsed


def _draw_drama_subtitle_on_frame(
    frame: Image.Image,
    subtitle: str,
    scene_tag: str,
    drama_title: str,
) -> Image.Image:
    """Overlay clean K-drama cinema letterbox & crisp Korean subtitle bar on an extracted video frame."""
    canvas = frame.convert("RGBA")
    w, h = canvas.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Top subtle film header
    top_h = max(42, int(h * 0.06))
    draw.rectangle([(0, 0), (w, top_h)], fill=(10, 15, 28, 145))
    f_badge = _load_korean_font(max(13, int(w * 0.028)), bold=True)
    f_title = _load_korean_font(max(13, int(w * 0.027)), bold=False)
    draw.rounded_rectangle([(14, 9), (128, top_h - 9)], radius=12, fill=(245, 158, 11, 235))
    draw.text((24, 12), f"DRAMA · {scene_tag}", fill=(15, 23, 42, 255), font=f_badge)
    draw.text((138, 12), drama_title[:22], fill=(241, 245, 249, 240), font=f_title)

    # Bottom gradient cinema subtitle bar
    sub_h = max(90, int(h * 0.14))
    for dy in range(sub_h):
        alpha = int(215 * ((dy / sub_h) ** 1.15))
        draw.line([(0, h - sub_h + dy), (w, h - sub_h + dy)], fill=(8, 12, 22, alpha))

    clean_sub = (subtitle or "").strip()
    if clean_sub:
        font_sz = max(18, int(w * 0.042))
        f_sub = _load_korean_font(font_sz, bold=True)
        bbox = draw.textbbox((0, 0), clean_sub, font=f_sub)
        tw = bbox[2] - bbox[0]
        if tw > w - 36:
            f_sub = _load_korean_font(max(15, int(w * 0.033)), bold=True)
            bbox = draw.textbbox((0, 0), clean_sub, font=f_sub)
            tw = bbox[2] - bbox[0]
        tx = max(18, (w - tw) // 2)
        ty = h - int(sub_h * 0.62)
        draw.text((tx + 2, ty + 2), clean_sub, fill=(0, 0, 0, 230), font=f_sub)
        draw.text((tx, ty), clean_sub, fill=(255, 255, 255, 255), font=f_sub)

    return Image.alpha_composite(canvas, overlay).convert("RGB")


def _extract_video_to_smartstore_gif(
    mp4_path: Path,
    gif_path: Path,
    scenes: list[dict[str, Any]],
    drama_title: str,
    target_width: int = 480,
) -> tuple[int, int]:
    """Extract smooth real live-action frames from MP4 video and save SmartStore CDN animated GIF (< 6MB)."""
    ffmpeg_bin = _resolve_ffmpeg_binary()
    if not ffmpeg_bin:
        raise ShortformGenerationError(
            "실사 MP4를 스마트스토어 상단 애니메이션으로 변환할 ffmpeg를 찾을 수 없습니다."
        )

    with tempfile.TemporaryDirectory(prefix="acs_realvid_gif_") as tmp:
        tmp_dir = Path(tmp)
        res = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(mp4_path),
                "-vf",
                f"fps=5,scale={target_width}:-2:flags=lanczos",
                str(tmp_dir / "frame_%03d.jpg"),
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        raw_files = sorted(tmp_dir.glob("frame_*.jpg"))
        if res.returncode != 0 or not raw_files:
            raise ShortformGenerationError(
                f"생성된 실사 영상(MP4)에서 프레임을 추출하지 못했습니다: {res.stderr[:180]}"
            )

        # Keep up to 42 crisp real-motion frames (~8.4s at 5fps) for smooth loop under 6MB
        sampled = raw_files[:42]
        total = len(sampled)
        styled_frames: list[Image.Image] = []
        out_w, out_h = target_width, target_width

        for idx, fp in enumerate(sampled):
            sc_idx = min(len(scenes) - 1, int(idx * len(scenes) / max(1, total))) if scenes else 0
            sc = scenes[sc_idx] if scenes else {}
            img = Image.open(fp).convert("RGB")
            out_w, out_h = img.size
            styled_frames.append(
                _draw_drama_subtitle_on_frame(
                    img,
                    subtitle=str(sc.get("korean_subtitle") or ""),
                    scene_tag=f"0{sc_idx + 1}",
                    drama_title=drama_title,
                )
            )

        quantized = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=144) for f in styled_frames]
        gif_path.parent.mkdir(parents=True, exist_ok=True)
        quantized[0].save(
            gif_path,
            save_all=True,
            append_images=quantized[1:],
            duration=200,
            loop=0,
            optimize=True,
        )

        # Ensure file size stays safely under Naver CDN 6.5MB limit
        if gif_path.stat().st_size > 6_200_000:
            smaller_w = 360
            smaller_h = max(360, int(out_h * (smaller_w / max(1, out_w))))
            smaller = [
                f.resize((smaller_w, smaller_h), Image.Resampling.LANCZOS).convert(
                    "P", palette=Image.Palette.ADAPTIVE, colors=112
                )
                for f in styled_frames[::2]
            ]
            smaller[0].save(
                gif_path,
                save_all=True,
                append_images=smaller[1:],
                duration=360,
                loop=0,
                optimize=True,
            )
            out_w, out_h = smaller_w, smaller_h

        return out_w, out_h


def _compose_product_anchored_drama_first_frame(
    product: Product,
    scenario: dict[str, Any],
    ref_image_bytes: bytes | None,
    ref_mime: str,
    or_key: str,
    aspect_ratio: str,
    out_path: Path,
) -> tuple[str | None, str]:
    """Generate a cinematic Korean drama opening frame with the ACTUAL selling product naturally integrated."""
    if not ref_image_bytes:
        return None, ""

    ref_data_uri = f"data:{ref_mime};base64,{base64.b64encode(ref_image_bytes).decode('ascii')}"
    if not or_key:
        # Fallback to raw reference image as first frame if no OpenRouter key
        return ref_data_uri, ""

    scenes = scenario.get("scenes") or []
    scene_hint = (
        f"{scenes[0].get('visual_prompt_en', '')} {scenes[1].get('visual_prompt_en', '')}"
        if len(scenes) >= 2
        else str(scenario.get("scenario_summary") or "")
    )
    frame_prompt = (
        f"Photorealistic Korean movie / K-drama still frame ({aspect_ratio} cinema framing) showing the EXACT product "
        f"from the reference image ({product.product_name}) — preserving its exact real shape, color, material, and "
        f"packaging/glow details — naturally placed and used inside a real cozy Korean home or daily lifestyle scene. "
        f"Scene context: {scene_hint}. "
        f"Shot on 35mm cinema lens, warm natural lighting, realistic human presence, authentic Korean interior, "
        f"NO white studio background, NO text, NO watermark, NO split collage, NO ad banner."
    )
    try:
        img_bytes, mime, _ = openrouter_generate_image(
            api_key=or_key,
            prompt=frame_prompt,
            aspect_ratio=aspect_ratio or "9:16",
            ref_image_data_uri=ref_data_uri,
            timeout=65,
        )
        # Normalize to clean JPEG for fast video API upload
        pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        pil_img.thumbnail((1080, 1080), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=90)
        jpg_bytes = buf.getvalue()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(jpg_bytes)
        data_uri = f"data:image/jpeg;base64,{base64.b64encode(jpg_bytes).decode('ascii')}"
        return data_uri, f"/generated/{out_path.name}?v={int(time.time())}"
    except Exception:
        # If keyframe composition fails, still anchor video with actual product photo
        return ref_data_uri, ""


def _build_cinema_video_prompt(product: Product, scenario: dict[str, Any], duration_seconds: int) -> str:
    scenes = scenario.get("scenes") or []
    beats = " ".join(
        f"[{s.get('time_range', '')}] {s.get('visual_prompt_en', '')}"
        for s in scenes[:4]
    )
    summary = str(scenario.get("scenario_summary") or "").strip()
    return (
        f"Cinematic {duration_seconds}-second Korean mini-drama live-action film shot on 35mm cinema camera. "
        f"NOT a commercial advertisement and NOT a slideshow; continuous natural movie storytelling with smooth "
        f"camera movement, realistic human acting, natural ambient sound, and warm K-drama color grading. "
        f"The exact product shown in the starting frame ({product.product_name}) remains visually consistent "
        f"in shape, color, and glow as a natural part of the story so viewers feel curious about what it is. "
        f"Story flow: {beats} "
        f"{f'Korean director note: {summary}' if summary else ''} "
        f"No on-screen text, no logos, no watermarks, no hard-sell graphics."
    )


def _try_generate_with_direct_gemini_omni(
    product: Product,
    video_prompt: str,
    ref_image_bytes: bytes | None,
    ref_mime: str,
    gem_key: str,
    duration_seconds: int,
    aspect_ratio: str,
    mp4_path: Path,
) -> tuple[Path, str]:
    """Secondary real-video engine: Direct Google Gemini Omni 1.2 Flash via google-genai Interactions API."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=gem_key, http_options=types.HttpOptions(timeout=300_000))
    input_parts: list[dict[str, Any]] = []

    if ref_image_bytes:
        suffix = ".png" if "png" in ref_mime else ".jpg"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
            tf.write(ref_image_bytes)
            tmp_img_path = Path(tf.name)
        try:
            uploaded = client.files.upload(file=str(tmp_img_path))
            for _ in range(20):
                meta = client.files.get(name=uploaded.name)
                st = str(getattr(meta, "state", "") or "").upper()
                if "ACTIVE" in st:
                    uploaded = meta
                    break
                if "FAILED" in st:
                    raise RuntimeError("Gemini Files API 이미지 업로드 실패")
                time.sleep(1.5)
            input_parts.append(
                {
                    "type": "image",
                    "uri": uploaded.uri,
                    "mime_type": getattr(uploaded, "mime_type", None) or ref_mime,
                }
            )
        finally:
            try:
                tmp_img_path.unlink(missing_ok=True)
            except Exception:
                pass

    input_parts.append({"type": "text", "text": video_prompt})
    clean_dur = max(3, min(15, int(duration_seconds or 8)))
    interaction = client.interactions.create(
        model="gemini-omni-1.2-flash",
        input=input_parts,
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": aspect_ratio or "9:16",
            "duration": f"{clean_dur}s",
            "resolution": "360p",
        },
    )
    output_video = getattr(interaction, "output_video", None)
    if not output_video or not getattr(output_video, "uri", None):
        raise RuntimeError("Gemini Omni 1.2 Flash 응답에 영상 URI가 없습니다.")

    video_bytes = client.files.download(file=output_video.uri)
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    mp4_path.write_bytes(video_bytes)
    return mp4_path, "gemini/gemini-omni-1.2-flash"


def _format_human_failure_reason(raw_errors: list[str]) -> str:
    joined = " | ".join(raw_errors)
    if "402" in joined or "prepayment credits are depleted" in joined or "insufficient" in joined.lower():
        return (
            "실사 영상 생성 AI 크레딧이 부족합니다 (HTTP 402). "
            "OpenRouter(https://openrouter.ai/settings/credits) 또는 "
            "Gemini AI Studio(https://aistudio.google.com/projects) 크레딧을 충전한 뒤 [재시도]해 주세요."
        )
    if "401" in joined or "API key" in joined or "키가 설정되지" in joined:
        return (
            "실사 영상 생성 AI API 키가 설정되지 않았거나 유효하지 않습니다. "
            "OPENROUTER_API_KEY 또는 GEMINI_API_KEY 설정을 확인해 주세요."
        )
    return f"드라마 실사 숏폼 영상 생성 실패 (라이브 보류됨): {joined[:280]}"


def generate_drama_shortform_for_product(
    product: Product,
    api_key: str | None = None,
    custom_scenario: str | None = None,
    custom_subtitles: list[str] | None = None,
    custom_title: str | None = None,
    duration_seconds: int = 8,
    aspect_ratio: str = "9:16",
    extra_reference_images: list[str] | None = None,
) -> DramaShortformResult:
    """Generate a REAL movie/drama live-action MP4 video + SmartStore top animated GIF.

    NEVER generates a photo slideshow. Raises ShortformGenerationError if real video generation fails
    so SmartStore live publishing is strictly held.
    """
    settings = get_settings()
    or_key = (api_key if is_openrouter_key(api_key) else settings.openrouter_api_key).strip()
    gem_key = (
        api_key if (api_key and not is_openrouter_key(api_key)) else settings.gemini_api_key
    ).strip()

    if not or_key and not gem_key:
        raise ShortformGenerationError(
            "드라마 실사 영상 생성을 위한 AI API 키(OPENROUTER_API_KEY 또는 GEMINI_API_KEY)가 설정되지 않았습니다."
        )

    ref_loaded = _load_product_reference_image(product, extra_urls=extra_reference_images)
    ref_bytes, ref_mime = ref_loaded if ref_loaded else (None, "image/jpeg")

    # 1. Plan drama scenario & subtitles (incorporating user edits when provided)
    scenario = generate_drama_scenario(
        product=product,
        ref_image_bytes=ref_bytes,
        ref_mime=ref_mime,
        api_key=api_key,
        user_concept=custom_scenario,
        custom_subtitles=custom_subtitles,
        custom_title=custom_title,
    )
    scenes = list(scenario.get("scenes") or [])[:4]
    if len(scenes) < 4:
        scenario = _build_default_drama_scenario(product)
        scenes = list(scenario.get("scenes") or [])[:4]

    slug = _safe_slug(product.supplier_product_code or product.id)
    mp4_path = GENERATED_DIR / f"{slug}_drama_shortform.mp4"
    gif_path = GENERATED_DIR / f"{slug}_drama_shortform.gif"
    first_frame_path = GENERATED_DIR / f"{slug}_drama_first_frame.jpg"

    clean_dur = max(4, min(15, int(duration_seconds or 8)))
    clean_ratio = aspect_ratio if aspect_ratio in ("9:16", "16:9", "1:1") else "9:16"

    # 2. Compose product-anchored cinematic opening frame (reflects actual selling product image)
    first_frame_uri, first_frame_url = _compose_product_anchored_drama_first_frame(
        product=product,
        scenario=scenario,
        ref_image_bytes=ref_bytes,
        ref_mime=ref_mime,
        or_key=or_key,
        aspect_ratio=clean_ratio,
        out_path=first_frame_path,
    )

    video_prompt = _build_cinema_video_prompt(product, scenario, clean_dur)
    provider_errors: list[str] = []
    used_engine = ""

    # 3A. Primary Engine: OpenRouter Real Video Generation API (Seedance 2.5 Flash / Gemini Omni 1.2 Flash / Veo 3.1 Lite)
    if or_key:
        try:
            mp4_bytes, used_engine, _meta = openrouter_generate_video(
                api_key=or_key,
                prompt=video_prompt,
                first_frame_data_uri=first_frame_uri,
                aspect_ratio=clean_ratio,
                duration=clean_dur,
            )
            mp4_path.parent.mkdir(parents=True, exist_ok=True)
            mp4_path.write_bytes(mp4_bytes)
        except Exception as e:
            provider_errors.append(f"OpenRouter Video: {str(e)[:200]}")

    # 3B. Secondary Engine: Direct Gemini Omni 1.2 Flash (if OpenRouter failed & GEMINI_API_KEY is available)
    if not used_engine and gem_key:
        try:
            _, used_engine = _try_generate_with_direct_gemini_omni(
                product=product,
                video_prompt=video_prompt,
                ref_image_bytes=first_frame_path.read_bytes() if first_frame_path.exists() else ref_bytes,
                ref_mime="image/jpeg" if first_frame_path.exists() else ref_mime,
                gem_key=gem_key,
                duration_seconds=clean_dur,
                aspect_ratio=clean_ratio,
                mp4_path=mp4_path,
            )
        except Exception as e:
            provider_errors.append(f"Gemini Omni Video: {str(e)[:200]}")

    # STRICT ANTI-SLIDESHOW GATE: never fake a video with static slides!
    if not used_engine or not mp4_path.exists() or mp4_path.stat().st_size < 5000:
        raise ShortformGenerationError(_format_human_failure_reason(provider_errors))

    # 4. Extract real video frames into SmartStore top-of-detail-page animated GIF with Korean subtitles
    drama_title = str(scenario.get("drama_title") or "일상 속 실제 사용 드라마")
    out_w, out_h = _extract_video_to_smartstore_gif(
        mp4_path=mp4_path,
        gif_path=gif_path,
        scenes=scenes,
        drama_title=drama_title,
        target_width=480 if clean_ratio == "9:16" else 640,
    )

    ts = int(time.time())
    return DramaShortformResult(
        drama_title=drama_title,
        curiosity_line=str(scenario.get("curiosity_line") or ""),
        scenario_summary=str(scenario.get("scenario_summary") or ""),
        hook_0_3s=str(scenario.get("hook_0_3s") or ""),
        body_3_12s=str(scenario.get("body_3_12s") or ""),
        cta_12_15s=str(scenario.get("cta_12_15s") or ""),
        scenes=scenes,
        engine=used_engine,
        gif_url=f"/generated/{gif_path.name}?v={ts}",
        gif_local_path=str(gif_path),
        video_url=f"/generated/{mp4_path.name}?v={ts}",
        video_local_path=str(mp4_path),
        first_frame_url=first_frame_url,
        width=out_w,
        height=out_h,
        duration_seconds=clean_dur,
    )
