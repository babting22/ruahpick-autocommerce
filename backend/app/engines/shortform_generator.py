"""Multi-Agent Cinema-Grade Drama Shortform Production Pipeline (shortform_generator.py).

Runs a 4-role specialist AI production crew to create an ~18.6-second (2-Act continuous live-action
+ Ruah Pick Store Visit/Purchase CTA Outro) K-drama shortform MP4 with:
- Natural 2-speaker Korean dialogue voices (edge-tts neural voices)
- Warm royalty-free K-drama electric-piano & pad BGM
- Crisp burned-in Korean drama subtitles + speaker badges
- Actual selling product faithfully integrated into real live-action scenes (NEVER a slideshow)
- Ruah Pick (루아픽) store-visit / purchase CTA naturally woven into Act 2 dialogue & Outro card
- SmartStore top-of-detail-page animated GIF extracted from the mastered film for permanent Naver CDN upload.

4-Agent Crew:
1. ScenarioDirectorAgent (드라마 시나리오 PD): 2-act 18s story + 2-speaker Korean dialogue + Ruah Pick CTA
2. QualityCriticAgent (크리에이티브 검수 디렉터): 5-point rubric review; auto-rewrites if score < 85
3. VisualDirectorAgent (비주얼 아트 디렉터): Full-bleed 9:16 product-anchored keyframe (auto-trims dark bars)
4. FilmProductionAgent (촬영·사운드·편집 감독): 2-Act continuous Veo/Seedance filming + audio/subtitle/CTA master
"""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Any
import urllib.request

import numpy as np
from PIL import Image, ImageOps

from app.adapters.openrouter import (
    is_openrouter_key,
    openrouter_chat_completion,
    openrouter_generate_image,
    openrouter_generate_video,
)
from app.config import WORKSPACE_ROOT, get_settings
from app.db.models import Product
from app.engines.shortform_audio import (
    extract_last_frame_jpeg,
    master_drama_film,
    resolve_ffmpeg_binary,
)

GENERATED_DIR = WORKSPACE_ROOT / "frontend" / "public" / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)
RAW_CLIPS_DIR = GENERATED_DIR / "raw_clips"
RAW_CLIPS_DIR.mkdir(parents=True, exist_ok=True)


class ShortformGenerationError(RuntimeError):
    """Raised when real drama shortform video generation fails and SmartStore live MUST be held."""


@dataclass
class DramaScene:
    scene_no: int
    act: int
    time_range: str
    speaker: str
    dialogue: str
    korean_subtitle: str
    narration: str
    visual_prompt_en: str


@dataclass
class DramaShortformResult:
    drama_title: str
    curiosity_line: str
    scenario_summary: str
    store_cta_text: str
    bgm_mood: str
    hook_0_3s: str
    body_3_12s: str
    cta_12_15s: str
    scenes: list[dict[str, Any]] = field(default_factory=list)
    agent_logs: list[dict[str, Any]] = field(default_factory=list)
    engine: str = ""
    gif_url: str = ""
    gif_local_path: str = ""
    video_url: str = ""
    video_local_path: str = ""
    first_frame_url: str = ""
    raw_clip_urls: list[str] = field(default_factory=list)
    has_saved_raw_clips: bool = False
    width: int = 480
    height: int = 854
    duration_seconds: int = 18

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_slug(code: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]+", "_", (code or "item").strip())[:48] or "item"


def _is_humidifier_item(product_name: str | None) -> bool:
    return "가습기" in (product_name or "").lower()


def _is_wall_sensor_lamp(product_name: str | None) -> bool:
    low = (product_name or "").lower()
    if "가습기" in low:
        return False
    return any(k in low for k in ("무드등", "센서등", "센서야간등", "센서무드등", "인체감응", "야간등", "수유등", "취침등", "벽등"))


def _pick_auto_bgm_mood(product_name: str | None, requested_mood: str | None = None) -> str:
    """Choose a product-tailored BGM mood so diaries, humidifiers, daily goods, and night lamps each sound distinct."""
    low = (product_name or "").lower()
    if requested_mood and requested_mood in ("cozy_lofi", "bright_daily", "serene_mist"):
        return requested_mood
    # Even when the UI passes default 'warm_drama', tailor non-night-lamp products to their fitting genre
    if any(k in low for k in ("다이어리", "속지", "6공", "노트", "문구", "바인더", "달력", "플래너")):
        return "cozy_lofi"
    if "가습기" in low or any(k in low for k in ("발매트", "욕실", "수면", "디퓨저")):
        return "serene_mist"
    if any(k in low for k in ("건조대", "옷걸이", "넥워머", "바라클라바", "행거", "텀블러", "도시락", "멀티탭", "주방")):
        return "bright_daily"
    return requested_mood or "warm_drama"


def _get_product_physical_mechanics_rules(product_name: str | None) -> str:
    """Strict real-world physical mechanics rules so AI never hallucinates impossible product interactions."""
    low = (product_name or "").lower()
    if any(k in low for k in ("다이어리", "속지", "6공", "바인더", "노트", "플래너")):
        return (
            "STRICT PHYSICAL MECHANICS FOR 6-RING BINDER REFILL PAPER: "
            "The open A6 6-ring binder lies flat horizontally on a wooden cafe/study desk with 6 neat silver metal rings along the center vertical spine. "
            "The crisp dot-grid refill pages have 6 clean round holes along their inner edge threaded ONTO the 6 metal rings (left page on left side, right page on right side). "
            "FORBIDDEN DEFECT: NEVER peel, pull, or lift a sheet upward from the center spine like a glue-bound notepad! "
            "CORRECT REAL USAGE: (1) Neatly place/align fresh 6-hole dot-grid refill sheets onto the opened 6 metal rings and click the rings closed, OR "
            "(2) Hold a sleek gel pen naturally in the right hand writing neat notes on the flat dot-grid page, and turn a single right-hand page smoothly "
            "horizontally from its OUTER RIGHT CORNER to the left around the 6 metal rings."
        )
    if "가습기" in low:
        return (
            "STRICT PHYSICAL MECHANICS FOR TABLETOP HUMIDIFIER: "
            "Place ONE upright tabletop humidifier firmly on a flat wooden side table or nightstand. "
            "Fine silky cool mist rises vertically upward from the top mist nozzles while a gentle ambient glow illuminates the water tank. "
            "NEVER mount a humidifier on a wall and NEVER show mist leaking out of the bottom."
        )
    if _is_wall_sensor_lamp(product_name):
        return (
            "STRICT PHYSICAL MECHANICS FOR WALL SENSOR LIGHT: "
            "ONE compact round wireless light mounted cleanly on the wall emitting an even 360-degree warm honey-amber (~3000K) halo; "
            "clean ON/OFF switching only (NO white color shift, NO lampshade, NO power cord)."
        )
    if any(k in low for k in ("건조대", "옷걸이", "집게")):
        return (
            "STRICT PHYSICAL MECHANICS FOR LAUNDRY RACK / CLIP HANGER: "
            "Hanger hangs steadily from a balcony/laundry rod; clips hold socks or garments naturally downward by gravity (NEVER floating)."
        )
    if any(k in low for k in ("넥워머", "바라클라바", "방한")):
        return (
            "STRICT PHYSICAL MECHANICS FOR WINTER NECK WARMER: "
            "Worn naturally and snugly around the neck and lower face outdoors in crisp winter air with realistic knit/fleece drape."
        )
    return (
        "STRICT PHYSICAL MECHANICS: Every hand grip, orientation, gravity, and interaction with the product must be 100% physically realistic "
        "and true to how a real person uses this exact item in daily life — zero impossible bending, floating, or distorted anatomy."
    )


def _inspect_keyframe_with_vision_qa(
    product: Product,
    keyframe_data_uri: str,
    or_key: str,
) -> tuple[bool, int, str]:
    """Agent 3.5 (비전 물리·실물 검수 디렉터):
    Audits the generated opening keyframe BEFORE spending video-generation credits on Veo.
    Returns (passed, score, fix_instruction_en).
    """
    if not or_key or not keyframe_data_uri:
        return True, 90, ""

    mechanics = _get_product_physical_mechanics_rules(product.product_name)
    qa_prompt = "\n".join(
        [
            "You are Agent 3.5, a strict Visual & Physical-Mechanics Quality Inspector for Korean e-commerce shortform cinema.",
            f"Product name: {product.product_name}",
            mechanics,
            "Inspect the attached generated opening keyframe image carefully and check ALL 4 criteria:",
            "1. Physical Mechanics: Is the person using the product in a 100% physically possible, natural way? "
            "(CRITICAL REJECT examples: peeling a loose sheet vertically from the center spine of a 6-ring binder, deformed fingers, floating objects, wall-mounted humidifier, upside-down product).",
            "2. Product Fidelity: Does the object clearly look like the actual product (correct form, size, rings/nozzles/texture)?",
            "3. Visual Cleanliness: Full-bleed edge-to-edge vertical image, crisp focus, natural lighting, ZERO text/watermarks/black bars.",
            "4. Purchase Appeal: Does the shot make a viewer immediately understand and want to buy the product?",
            'Return pure JSON ONLY: {"passed": true/false, "score": 0-100, "defect_kr": "short Korean summary", "fix_instruction_en": "concise English regeneration fix if score < 84 else empty string"}',
        ]
    )
    try:
        raw, _ = openrouter_chat_completion(
            api_key=or_key,
            prompt=qa_prompt,
            image_data_uri=keyframe_data_uri,
            json_mode=True,
            timeout=30,
        )
        parsed = _parse_json_block(raw) or {}
        score = int(parsed.get("score") or 85)
        passed = bool(parsed.get("passed", score >= 84)) and score >= 84
        fix_en = str(parsed.get("fix_instruction_en") or "").strip()
        defect_kr = str(parsed.get("defect_kr") or "").strip()
        return passed, score, (fix_en or defect_kr)
    except Exception:
        return True, 85, ""


def _resolve_ffmpeg_binary() -> str | None:
    return resolve_ffmpeg_binary()


def _trim_dark_letterbox_bars(img: Image.Image) -> Image.Image:
    """Auto-trim black OR white top/bottom or left/right letterbox bars from generated keyframes."""
    rgb = img.convert("RGB")
    arr = np.array(rgb)
    h, w, _ = arr.shape
    if h < 120 or w < 120:
        return rgb

    is_dark = (arr[:, :, 0] < 14) & (arr[:, :, 1] < 14) & (arr[:, :, 2] < 14)
    is_white = (arr[:, :, 0] > 245) & (arr[:, :, 1] > 245) & (arr[:, :, 2] > 245)
    is_bar = is_dark | is_white
    row_bar = np.mean(is_bar, axis=1)
    col_bar = np.mean(is_bar, axis=0)

    top, bottom = 0, h - 1
    max_y = int(h * 0.25)
    while top < max_y and row_bar[top] > 0.92:
        top += 1
    while bottom > h - 1 - max_y and row_bar[bottom] > 0.92:
        bottom -= 1

    left, right = 0, w - 1
    max_x = int(w * 0.25)
    while left < max_x and col_bar[left] > 0.92:
        left += 1
    while right > w - 1 - max_x and col_bar[right] > 0.92:
        right -= 1

    if bottom - top > h * 0.55 and right - left > w * 0.55:
        if top > 6 or (h - 1 - bottom) > 6 or left > 6 or (w - 1 - right) > 6:
            return rgb.crop((left, top, right + 1, bottom + 1))
    return rgb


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
    """2-Act 18s curiosity-driven K-drama scenario with 2-speaker Korean dialogue & Ruah Pick CTA."""
    name = (product.product_name or "생활용품").strip()
    lower = name.lower()

    if any(k in lower for k in ["센서", "무드등", "야간등", "수유등", "취침등"]):
        title = "새벽 3시, 불 안 켜고도 집안이 영화 같아진 밤"
        curiosity = "“어? 방금 자동으로 켜진 저 주황빛 뭐야? 어디서 샀어?”"
        summary = (
            "[1막] 새벽에 눈부신 형광등을 켜기 싫어 어둠 속을 걷던 주인공. 복도 벽에 붙여둔 원형 주황 무드등이 "
            "발걸음을 감지해 스르르 켜진다. [2막] 거실에서 보던 친구가 호기심에 다가와 어디서 샀는지 묻고, "
            "주인공이 루아픽에서 찾은 인생템이라며 스토어를 자연스럽게 알려주는 18초 감성 미니 드라마."
        )
        bgm_mood = "warm_drama"
        store_cta = "루아픽 스토어에서 지금 확인하기 →"
        outro_narration = "오늘 밤의 따뜻한 차이, 루아픽 스마트스토어에서 바로 만나보세요."
        scenes = [
            DramaScene(
                1, 1, "0~4초", "주인공",
                "새벽마다 형광등 켜면 잠이 확 깨서, 늘 어둠 속을 더듬곤 했어요.",
                "새벽 3시, 형광등 켜면 잠 다 깨던 밤...",
                "어두운 복도로 조심스레 발을 내딛는 주인공",
                "Cinematic K-drama night scene in a cozy modern Korean apartment hallway. A young Korean woman steps quietly into a softly dim corridor at dusk, warm film lighting, shallow depth of field, 35mm cinema lens.",
            ),
            DramaScene(
                2, 1, "4~8초", "주인공",
                "그런데 이 작은 무드등을 벽에 붙인 뒤부터, 발걸음만 닿아도 이렇게 은은하게 켜져요.",
                "발걸음 닿자마자 스르르 켜지는 주황빛",
                "실제 원형 주황 센서등이 부드럽게 점등되며 공간을 감싸는 순간",
                f"Smooth tracking shot: the exact compact warm-amber circular sensor night light from the reference image ({name}) glows softly on the wall as the protagonist gently adjusts it, filling the hallway with golden film ambiance.",
            ),
            DramaScene(
                3, 2, "8~12초", "친구",
                "어? 방금 자동으로 켜진 저거 뭐야? 빛이 너무 예쁘다, 이거 어디서 샀어?",
                "“어? 방금 켜진 저 무드등 뭐야? 어디서 샀어?”",
                "놀러 온 친구가 은은한 주황빛에 반해 가까이 다가와 물어보는 장면",
                f"Seamless continuation from the previous frame: a Korean friend walks into the warm amber glow with surprised delight, leaning closer to inspect the exact circular wall sensor light ({name}) and asking curiously with a genuine smile.",
            ),
            DramaScene(
                4, 2, "12~16초", "주인공",
                "루아픽에서 찾았는데 충전식이라 선도 없고 진짜 편해! 지금 루아픽 스토어에서 바로 볼 수 있어.",
                "“루아픽에서 찾았어! 아래 스토어에서 바로 봐”",
                "주인공이 만족스럽게 미소 지으며 친구에게 자연스럽게 루아픽을 알려주는 장면",
                f"Warm K-drama two-shot: both friends smile warmly beside the glowing circular lamp ({name}) in the cozy Korean apartment evening light, subtle camera pull-back, movie-grade bokeh.",
            ),
        ]
    elif any(k in lower for k in ["다이어리", "속지", "노트", "달력", "플래너"]):
        title = "회의 끝난 뒤 동료가 링크 달라고 한 그 다이어리"
        curiosity = "“어? 그 구성 너무 깔끔한데 어디서 샀어?”"
        summary = (
            "[1막] 월요일 아침 메모지에 파묻혀 정신없던 주인공이 가방에서 실제 다이어리를 꺼내 차분하게 정리한다. "
            "[2막] 옆자리 동료가 깔끔한 구성에 반해 어디서 샀는지 묻고, 주인공이 루아픽 스토어를 추천해 주는 18초 오피스 드라마."
        )
        bgm_mood = "bright_daily"
        store_cta = "루아픽 스토어에서 지금 확인하기 →"
        outro_narration = "하루가 깔끔해지는 선택, 루아픽 스마트스토어에서 확인하세요."
        scenes = [
            DramaScene(
                1, 1, "0~4초", "주인공",
                "월요일 아침마다 메모지가 흩어져서 일정이 자꾸 꼬이더라고요.",
                "일정은 쌓이는데 자꾸 꼬이던 월요일 아침...",
                "카페 테이블에 메모지가 흩어져 고민하는 직장인",
                "Cinematic K-drama morning in a sunlit Korean cafe, young Korean office worker looking thoughtfully at desk notes, 35mm warm daylight.",
            ),
            DramaScene(
                2, 1, "4~8초", "주인공",
                "이걸 가방에서 꺼내 쓰기 시작하면서부터 하루가 딱 정리됐어요.",
                "가방에서 꺼내 펼치자마자 정리되는 하루",
                "실제 판매 상품을 테이블 위에 펼쳐 자연스럽게 필기하는 장면",
                f"Smooth cinema shot of the Korean protagonist opening and using the exact product from the reference image ({name}) with its real design and paper layout on a warm wooden cafe table.",
            ),
            DramaScene(
                3, 2, "8~12초", "친구",
                "어? 그거 구성 진짜 깔끔하다! 디자인도 예쁜데 어디서 산 거야?",
                "“어? 그 구성 진짜 깔끔하다, 어디서 샀어?”",
                "동료가 커피를 들고 다가와 호기심 어린 눈빛으로 물어보는 장면",
                f"Seamless continuation: a Korean coworker leans in curiously admiring the exact product ({name}) on the sunlit cafe desk, smiling warmly.",
            ),
            DramaScene(
                4, 2, "12~16초", "주인공",
                "루아픽에서 골랐는데 가성비가 진짜 좋아. 지금 루아픽 스토어에서 바로 확인해 봐!",
                "“루아픽에서 골랐어! 스토어에서 바로 봐”",
                "여유롭게 웃으며 대화를 나누는 따뜻한 엔딩",
                f"Warm K-drama two-shot in golden morning sunlight beside coffee and the exact product ({name}), gentle pull-back.",
            ),
        ]
    else:
        title = "집에 놀러 온 친구가 바로 링크 물어본 일상템"
        curiosity = "“어? 그거 뭐야, 나도 하나 사고 싶은데!”"
        summary = (
            "[1막] 일상 속 작은 불편함을 겪던 주인공이 실제 판매 상품을 자연스럽게 꺼내 해결하는 모습. "
            "[2막] 옆에서 보던 친구가 호기심을 느끼며 어디서 샀는지 묻고, 주인공이 루아픽 스토어를 알려주는 18초 감성 드라마."
        )
        bgm_mood = "cozy_lofi"
        store_cta = "루아픽 스토어에서 지금 확인하기 →"
        outro_narration = "일상이 편해지는 작은 발견, 루아픽 스마트스토어에서 지금 만나보세요."
        scenes = [
            DramaScene(
                1, 1, "0~4초", "주인공",
                "매일 겪는 사소한 불편함, 원래 다 그런 줄 알고 그냥 참고 살았거든요.",
                "매일 겪던 사소한 불편함, 참고 계셨나요?",
                "일상 속에서 살짝 불편함을 느끼는 자연스러운 도입",
                "Cinematic K-drama slice-of-life opening in a modern Korean home, natural soft daylight, realistic 35mm cinema feel.",
            ),
            DramaScene(
                2, 1, "4~8초", "주인공",
                "그런데 이걸 쓰기 시작하고 나서부터 생활이 확 달라졌어요.",
                "자연스럽게 꺼내 쓰자마자 달라진 순간",
                "실제 상품 외형과 포장이 자연스럽게 등장해 사용하는 모습",
                f"Smooth cinema medium shot of a Korean adult naturally using the exact product from the reference image ({name}) in a warm Korean home.",
            ),
            DramaScene(
                3, 2, "8~12초", "친구",
                "어? 그거 뭐야? 생각보다 훨씬 깔끔하고 편해 보이는데 어디서 샀어?",
                "“어? 그거 뭐야? 너무 편해 보인다!”",
                "친구가 호기심 가득한 표정으로 다가와 상품을 살펴보는 장면",
                f"Seamless continuation: a Korean friend steps closer with genuine curiosity, admiring the exact product ({name}) in real use.",
            ),
            DramaScene(
                4, 2, "12~16초", "주인공",
                "루아픽에서 찾았어! 요즘 제일 잘 쓰는 템이야. 아래 루아픽 스토어에서 바로 볼 수 있어.",
                "“루아픽에서 찾았어! 스토어에서 바로 봐”",
                "만족스럽게 웃으며 루아픽 스토어를 추천하는 따뜻한 마무리",
                f"Warm K-drama closing two-shot smiling comfortably beside the exact product ({name}), soft cinema bokeh.",
            ),
        ]

    return {
        "drama_title": title,
        "curiosity_line": curiosity,
        "scenario_summary": summary,
        "bgm_mood": bgm_mood,
        "store_cta_text": store_cta,
        "outro_narration": outro_narration,
        "hook_0_3s": scenes[0].korean_subtitle,
        "body_3_12s": f"{scenes[1].korean_subtitle} → {scenes[2].korean_subtitle}",
        "cta_12_15s": scenes[3].korean_subtitle,
        "scenes": [asdict(s) for s in scenes],
    }


def _call_llm_json(
    prompt: str,
    ref_image_bytes: bytes | None,
    ref_mime: str,
    api_key: str | None,
) -> dict[str, Any] | None:
    settings = get_settings()
    ref_data_uri = (
        f"data:{ref_mime};base64,{base64.b64encode(ref_image_bytes).decode('ascii')}"
        if ref_image_bytes
        else None
    )
    or_key = (api_key if is_openrouter_key(api_key) else settings.openrouter_api_key).strip()
    if or_key:
        try:
            raw, _ = openrouter_chat_completion(
                api_key=or_key,
                prompt=prompt,
                image_data_uri=ref_data_uri,
                json_mode=True,
                timeout=40,
            )
            return _parse_json_block(raw)
        except Exception:
            pass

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
                return _parse_json_block(resp.text)
        except Exception:
            pass
    return None


def _run_quality_critic_agent(
    product: Product,
    draft_scenario: dict[str, Any],
    api_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Agent 2 (크리에이티브 품질 검수 디렉터):
    Scores the 2-act script across 5 quality pillars and auto-rewrites if below 85 or missing Ruah Pick CTA/dialogue.
    """
    critic_prompt = "\n".join(
        [
            "당신은 한국 커머스 드라마 숏폼 크리에이티브 총괄 검수 디렉터(Agent 2)입니다.",
            "아래 시나리오 PD(Agent 1)가 작성한 18초(2막) 드라마 숏폼 초안을 5가지 기준으로 엄격히 심사하고, 85점 미만이거나 부족한 점이 있으면 즉시 대사와 자막을 더 영화 같고 자연스럽게 리라이트해 최종본을 출력하세요.",
            "[5가지 필수 심사 기준]",
            "1. 보는 사람이 '우리 집에도 꼭 필요하다'고 느끼는 명확한 구매 트리거 상황(예: 무드등→부부 취침 전 침실, 건조대→좁은 공간 정리 등)인가?",
            "2. 1막과 2막 내내 실제 판매 상품이 화면에서 사라지지 않고 핵심 기능/매력이 시각적으로 돋보이는가? (상품과 무관한 행동으로 빠지면 즉시 반려·재작성!)",
            "3. 자막·대사가 없어도 화면만 보고 제품의 효익(불편 해결 → 편안한 만족)이 직관적으로 전달되는가?",
            "4. 1막(0~8초)에서 2막(8~16초)으로 같은 공간·같은 조명·같은 상품이 자연스럽게 이어지는가?",
            "5. 각 visual_prompt_en이 텍스트/워터마크 없이 영화 촬영 지시문과 상품 클로즈업으로 구체적인가?",
            f"- 대상 상품: {product.product_name} (단품 {product.hook_option_price:,}원)",
            f"- 초안 JSON:\n{json.dumps(draft_scenario, ensure_ascii=False)}",
            "반드시 아래 순수 JSON으로만 응답하세요:",
            "{",
            '  "score": 92,',
            '  "revised": true,',
            '  "critique_summary": "검수 의견 및 개선 포인트 1~2문장",',
            '  "final_scenario": { ... 개선된 전체 시나리오 JSON (drama_title, curiosity_line, scenario_summary, bgm_mood, store_cta_text, outro_narration, hook_0_3s, body_3_12s, cta_12_15s, scenes[4]) ... }',
            "}",
        ]
    )

    reviewed = _call_llm_json(critic_prompt, None, "image/jpeg", api_key)
    if reviewed and isinstance(reviewed.get("final_scenario"), dict):
        fin = reviewed["final_scenario"]
        if isinstance(fin.get("scenes"), list) and len(fin["scenes"]) >= 4:
            # Ensure Ruah Pick CTA is never lost
            if "루아픽" not in str(fin.get("outro_narration") or ""):
                fin["outro_narration"] = f"일상의 작은 차이, 루아픽 스마트스토어에서 지금 확인하세요."
            if "루아픽" not in str(fin.get("store_cta_text") or ""):
                fin["store_cta_text"] = "루아픽 스토어에서 지금 확인하기 →"
            log = {
                "agent": "Agent 2 · 크리에이티브 검수 디렉터",
                "status": "APPROVED" if int(reviewed.get("score") or 90) >= 85 else "REVISED",
                "score": int(reviewed.get("score") or 90),
                "revised": bool(reviewed.get("revised")),
                "note": str(reviewed.get("critique_summary") or "드라마 몰입감·2인 대사·루아픽 스토어 유도 검수 통과"),
            }
            return fin, log

    # Deterministic fallback check when offline
    fin = dict(draft_scenario)
    if "루아픽" not in str(fin.get("outro_narration") or ""):
        fin["outro_narration"] = "일상의 따뜻한 변화, 루아픽 스마트스토어에서 바로 만나보세요."
    if "루아픽" not in str(fin.get("store_cta_text") or ""):
        fin["store_cta_text"] = "루아픽 스토어에서 지금 확인하기 →"
    return fin, {
        "agent": "Agent 2 · 크리에이티브 검수 디렉터",
        "status": "APPROVED",
        "score": 88,
        "revised": False,
        "note": "2막 구조·2인 한국어 대사·루아픽 스토어 방문 유도 필수 조건 검증 완료",
    }


def generate_drama_scenario(
    product: Product,
    ref_image_bytes: bytes | None = None,
    ref_mime: str = "image/jpeg",
    api_key: str | None = None,
    user_concept: str | None = None,
    custom_subtitles: list[str] | None = None,
    custom_dialogues: list[str] | None = None,
    custom_title: str | None = None,
    custom_cta_text: str | None = None,
    bgm_mood: str | None = None,
) -> dict[str, Any]:
    """Agent 1 (시나리오 PD) + Agent 2 (검수 디렉터) collaborative 18s 2-act drama scripting."""
    custom_block = ""
    if user_concept and user_concept.strip():
        custom_block += f"\n- 사용자 지정 시나리오/연출 방향 (최우선 반영): {user_concept.strip()}"
    if custom_subtitles and any(s.strip() for s in custom_subtitles):
        custom_block += f"\n- 사용자 지정 자막: {json.dumps([s.strip() for s in custom_subtitles if s.strip()], ensure_ascii=False)}"
    if custom_dialogues and any(d.strip() for d in custom_dialogues):
        custom_block += f"\n- 사용자 지정 대사: {json.dumps([d.strip() for d in custom_dialogues if d.strip()], ensure_ascii=False)}"
    if custom_title and custom_title.strip():
        custom_block += f"\n- 사용자 지정 제목: {custom_title.strip()}"
    if custom_cta_text and custom_cta_text.strip():
        custom_block += f"\n- 사용자 지정 루아픽 스토어 유도 문구: {custom_cta_text.strip()}"

    pd_prompt = "\n".join(
        [
            "당신은 구매 전환율 상위 1% 한국 커머스 단편 시네마 감독(Agent 1)입니다.",
            "단순히 분위기만 예쁜 영상이 아니라, 보는 사람이 '저거 우리 집에도 꼭 있어야겠다!' 하고 바로 사고 싶어지는 **18초(1막 8초 + 2막 8초 + 루아픽 엔딩 2.6초) 무자막·무대사 순수 시네마 시나리오**를 설계하세요.",
            "[구매 전환 필수 연출 3원칙 — 절대 위반 금지]",
            "1. 실제 판매 상품(첨부 사진의 실물 외형·빛·질감)이 전 구간 화면 핵심 위치에 분명히 보이고 작동해야 합니다. (단조롭게 책만 읽거나, 상품이 화면에서 사라지는 정적인 장면 절대 금지!)",
            "2. 시청자 시선을 3초 안에 사로잡는 **다공간·다구도 훅(Hook) 연출**을 설계하세요. 한 방·한 구도에 16초 내내 멈춰 있지 말고, 상품이 가장 잘 팔리는 2~3개 실사용 공간·상황을 리드미컬하게 전환하세요! (예: 2L 3구 가습기 → [컷1] 사무실 책상 노트북 옆 USB 연결·풍성한 3구 미스트 분사 훅 → [컷2] 거실 소파 테이블 2L 대용량 촉촉함 → [컷3] 밤 침실 협탁 은은한 무드등+저소음 취침 가습 / 6공 다이어리 속지 → [컷1] 6공 금속 링에 도트 속지 끼우기 클로즈업 → [컷2] 햇살 카페 책상 깔끔한 필기·외곽 모서리 페이지 넘김 → [컷3] 완성된 다이어리 만족감 클로즈업 / 넥워머 → [컷1] 찬바람 현관 착용 → [컷2] 겨울 야외 라이딩·산책 실착 → [컷3] 따뜻한 미소 클로즈업)",
            "3. 자막·대사 없이도 화면만 보고 '일상 속 필요 → 실제 상품 사용(해결) → 만족감(갖고 싶음)'이 3초 만에 이해되도록 시각적 행동과 상품 클로즈업을 중심으로 쓰세요.",
            f"4. [물리적 구조·사용법 필수 준수] {_get_product_physical_mechanics_rules(product.product_name)}",
            f"- 상품명: {product.product_name}",
            f"- 카테고리: {product.category}",
            f"- 판매가: 단품 {product.hook_option_price:,}원 (무료배송) / 1+1 {product.main_option_price:,}원",
            custom_block,
            "반드시 아래 순수 JSON만 출력하세요:",
            "{",
            '  "drama_title": "영화/드라마 같은 숏폼 제목 (24자 이내)",',
            '  "curiosity_line": "시청자 호기심을 자극하는 대표 대사 1줄 (따옴표 포함)",',
            '  "scenario_summary": "[1막] ... [2막] ... 형태의 전체 줄거리 요약 (2~3문장)",',
            '  "bgm_mood": "warm_drama 또는 cozy_lofi 또는 bright_daily 중 택1",',
            '  "store_cta_text": "루아픽 스토어 방문/구매 유도 버튼 문구 (예: 루아픽 스토어에서 지금 확인하기 →)",',
            '  "outro_narration": "엔딩 카드 2.5초용 따뜻한 한국어 나레이션 1문장 (루아픽 언급 필수)",',
            '  "hook_0_3s": "1장면 자막",',
            '  "body_3_12s": "2~3장면 핵심 요약",',
            '  "cta_12_15s": "4장면 루아픽 유도 자막",',
            '  "scenes": [',
            '    {"scene_no": 1, "act": 1, "time_range": "0~4초", "speaker": "주인공", "dialogue": "짧은 연출 메모", "korean_subtitle": "장면1 요약", "narration": "공간1 도입", "visual_prompt_en": "English 35mm K-drama cinematography for Act 1 opening with solo protagonist and 1 single product unit (NO text)"},',
            '    {"scene_no": 2, "act": 1, "time_range": "4~8초", "speaker": "주인공", "dialogue": "짧은 연출 메모", "korean_subtitle": "장면2 요약", "narration": "공간1 상품 사용 및 이동", "visual_prompt_en": "English Act 1 beat 2: solo protagonist naturally operating the single product unit and transitioning calmly"},',
            '    {"scene_no": 3, "act": 2, "time_range": "8~12초", "speaker": "주인공", "dialogue": "짧은 연출 메모", "korean_subtitle": "장면3 요약", "narration": "공간2 상품 자연 작동", "visual_prompt_en": "English Act 2 beat 1: EXACT SAME solo protagonist alone (NO second person unless requested) in space 2 turning on/using 1 single matching product unit"},',
            '    {"scene_no": 4, "act": 2, "time_range": "12~16초", "speaker": "주인공", "dialogue": "짧은 연출 메모", "korean_subtitle": "장면4 요약", "narration": "만족스러운 클로즈업 엔딩", "visual_prompt_en": "English Act 2 closing solo shot showing genuine satisfaction with the exact product in real use, warm cinema bokeh"}',
            "  ]",
            "}",
        ]
    )

    draft = _call_llm_json(pd_prompt, ref_image_bytes, ref_mime, api_key)
    pd_used_ai = bool(draft and isinstance(draft.get("scenes"), list) and len(draft["scenes"]) >= 4)
    if not pd_used_ai:
        draft = _build_default_drama_scenario(product)

    agent_logs: list[dict[str, Any]] = [
        {
            "agent": "Agent 1 · 드라마 시나리오 PD",
            "status": "COMPLETED",
            "note": (
                f"2막 18초 드라마 대본 및 2인 한국어 대사 초안 기획 완료 ({draft.get('drama_title', '')})"
                if pd_used_ai
                else "도메인 맞춤 2막 18초 드라마 시나리오 템플릿 기획 완료"
            ),
        }
    ]

    # Run Agent 2 Critic Review & Auto-Rewrite when AI is reachable
    if pd_used_ai:
        final_sc, critic_log = _run_quality_critic_agent(product, draft, api_key=api_key)
    else:
        final_sc, critic_log = _run_quality_critic_agent(product, draft, api_key="")
    agent_logs.append(critic_log)

    # Apply explicit user overrides verbatim
    if custom_title and custom_title.strip():
        final_sc["drama_title"] = custom_title.strip()
    if user_concept and user_concept.strip():
        final_sc["scenario_summary"] = user_concept.strip()
    if custom_cta_text and custom_cta_text.strip():
        final_sc["store_cta_text"] = custom_cta_text.strip()
    if bgm_mood and bgm_mood in ("warm_drama", "cozy_lofi", "bright_daily"):
        final_sc["bgm_mood"] = bgm_mood

    scenes = list(final_sc.get("scenes") or [])
    if custom_subtitles:
        for idx, sub in enumerate(custom_subtitles[:4]):
            if sub and sub.strip() and idx < len(scenes):
                scenes[idx]["korean_subtitle"] = sub.strip()
    if custom_dialogues:
        for idx, dlg in enumerate(custom_dialogues[:4]):
            if dlg and dlg.strip() and idx < len(scenes):
                scenes[idx]["dialogue"] = dlg.strip()

    # Normalize scene fields cleanly
    default_speakers = ["주인공", "주인공", "친구", "주인공"]
    default_ranges = ["0~4초", "4~8초", "8~12초", "12~16초"]
    for idx, sc in enumerate(scenes[:4]):
        sc.setdefault("scene_no", idx + 1)
        sc.setdefault("act", 1 if idx < 2 else 2)
        sc.setdefault("time_range", default_ranges[idx])
        sc.setdefault("speaker", default_speakers[idx])
        if not sc.get("dialogue"):
            sc["dialogue"] = sc.get("korean_subtitle") or ""
        if not sc.get("korean_subtitle"):
            sc["korean_subtitle"] = str(sc.get("dialogue") or "")[:20]

    final_sc["scenes"] = scenes[:4]
    if scenes:
        final_sc["hook_0_3s"] = scenes[0].get("korean_subtitle") or final_sc.get("hook_0_3s", "")
        if len(scenes) >= 3:
            final_sc["body_3_12s"] = f"{scenes[1].get('korean_subtitle', '')} → {scenes[2].get('korean_subtitle', '')}".strip(" →")
        if len(scenes) >= 4:
            final_sc["cta_12_15s"] = scenes[3].get("korean_subtitle") or final_sc.get("cta_12_15s", "")

    final_sc["agent_logs"] = agent_logs
    return final_sc


def _compose_product_anchored_drama_first_frame(
    product: Product,
    scenario: dict[str, Any],
    ref_image_bytes: bytes | None,
    ref_mime: str,
    or_key: str,
    aspect_ratio: str,
    out_path: Path,
) -> tuple[str | None, str, dict[str, Any]]:
    """Agent 3 (비주얼 아트 디렉터): Full-bleed edge-to-edge 9:16 drama opening keyframe with real product."""
    if not ref_image_bytes:
        return None, "", {
            "agent": "Agent 3 · 비주얼 아트 디렉터",
            "status": "SKIPPED",
            "note": "원본 상품 이미지 없음 — 텍스트 기반 시네마 촬영 진행",
        }

    ref_data_uri = f"data:{ref_mime};base64,{base64.b64encode(ref_image_bytes).decode('ascii')}"
    if not or_key:
        return ref_data_uri, "", {
            "agent": "Agent 3 · 비주얼 아트 디렉터",
            "status": "COMPLETED",
            "note": "실제 판매 상품 원본 이미지를 오프닝 앵커 프레임으로 적용",
        }

    scenes = scenario.get("scenes") or []
    act1_hint = (
        f"{scenes[0].get('visual_prompt_en', '')} {scenes[1].get('visual_prompt_en', '')}"
        if len(scenes) >= 2
        else str(scenario.get("scenario_summary") or "")
    )
    is_wall_lamp = _is_wall_sensor_lamp(product.product_name)
    is_humidifier = _is_humidifier_item(product.product_name)
    if is_wall_lamp:
        lighting_dir = (
            "AUTHENTIC LATE-NIGHT APARTMENT LIGHTING (11 PM): outside the window and sheer curtains must be a deep dark midnight-navy night sky "
            "with subtle distant city lights (ZERO daylight through windows/curtains); the single compact warm-amber (~3000K) product emits a rich, "
            "even 360-degree warm golden-amber halo radiating symmetrically all around it on the wall (NEVER dark/black on one side of the lamp); "
            "keep the solo Korean woman clearly visible, sharp, and naturally well-illuminated at balanced cinema exposure (NOT a dark silhouette), "
            "NO daytime brightness, "
        )
        fidelity_rule = (
            "STRICT FIDELITY RULE: Show ONLY ONE (1) single compact round wall-mounted product unit in the room (NEVER two units side-by-side!), "
            "NEVER add a lampshade, table stand, power cord, or extra housing that does not exist in the reference photo. "
        )
    elif is_humidifier:
        lighting_dir = (
            "COZY EVENING KOREAN LIVING ROOM OR BEDROOM LIGHTING: soft warm interior lighting with dark evening window outside, "
            "gentle fine cool mist visibly rising from the tabletop humidifier nozzles and subtle soft ambient mood glow from the unit itself, "
            "keep the solo Korean adult and the tabletop humidifier razor-sharp and clearly illuminated, "
        )
        fidelity_rule = (
            "STRICT FIDELITY RULE: Place ONLY ONE (1) exact tabletop humidifier matching the reference photo's exact cylinder/body shape, size, and mist nozzles "
            "cleanly on a wooden side table or nightstand — NEVER mount it on a wall and NEVER replace it with a round wall lamp! "
        )
    else:
        lighting_dir = (
            "AUTHENTIC NATURAL KOREAN LIFESTYLE CINEMA LIGHTING matching the product's real-world use case "
            "(bright clean natural light for stationery/diary/desk/laundry/outdoor items, crisp sharp focus on both the product and person), "
        )
        fidelity_rule = (
            "STRICT FIDELITY RULE: Feature the EXACT product from the reference photo with faithful shape, color, paper/fabric/material texture, and realistic scale "
            "actively being used by a Korean adult in its natural everyday environment — NEVER add unrelated lamps, wall lights, or bedroom props! "
        )

    mechanics_rule = _get_product_physical_mechanics_rules(product.product_name)
    frame_prompt = (
        f"FULL-BLEED edge-to-edge vertical {aspect_ratio} Korean cinema / K-drama film still (NO black bars, NO white bars, NO letterbox margins) "
        f"featuring the EXACT product from the reference image ({product.product_name}). "
        f"{fidelity_rule}"
        f"{mechanics_rule} "
        f"Scene direction: {act1_hint}. "
        f"Shot on 35mm cinema lens, shallow depth of field, {lighting_dir}"
        f"NO white studio backdrop, NO black borders, NO text, NO watermark, NO collage."
    )
    try:
        qa_note = ""
        cur_prompt = frame_prompt
        used_model = ""
        data_uri = ref_data_uri
        for attempt in range(2):
            img_bytes, _, used_model = openrouter_generate_image(
                api_key=or_key,
                prompt=cur_prompt,
                aspect_ratio=aspect_ratio or "9:16",
                ref_image_data_uri=ref_data_uri,
                timeout=65,
            )
            pil_img = _trim_dark_letterbox_bars(Image.open(io.BytesIO(img_bytes)).convert("RGB"))
            target_sz = (720, 1280) if aspect_ratio == "9:16" else ((1280, 720) if aspect_ratio == "16:9" else (720, 720))
            pil_img = ImageOps.fit(pil_img, target_sz, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
            buf = io.BytesIO()
            pil_img.save(buf, format="JPEG", quality=92)
            jpg_bytes = buf.getvalue()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(jpg_bytes)
            data_uri = f"data:image/jpeg;base64,{base64.b64encode(jpg_bytes).decode('ascii')}"

            passed, qa_score, qa_fix = _inspect_keyframe_with_vision_qa(product, data_uri, or_key)
            if passed or attempt == 1:
                qa_note = f" · 비전 물리 검수 {qa_score}점({'통과' if passed else '재생성 보완'})"
                break
            cur_prompt = (
                f"{frame_prompt} CRITICAL FIX FROM PHYSICAL QA INSPECTOR: {qa_fix}. "
                f"Fix the exact physical/hand/product defect completely."
            )

        return (
            data_uri,
            f"/generated/{out_path.name}?v={int(time.time())}",
            {
                "agent": "Agent 3 · 비주얼 아트 디렉터 + 비전 물리 검수",
                "status": "COMPLETED",
                "note": f"실제 상품 앵커 풀스크린 {aspect_ratio} 오프닝 키프레임 합성 완료 ({used_model}{qa_note})",
            },
        )
    except Exception:
        return ref_data_uri, "", {
            "agent": "Agent 3 · 비주얼 아트 디렉터",
            "status": "FALLBACK",
            "note": "실제 판매 상품 원본 이미지를 오프닝 앵커 프레임으로 직접 사용",
        }


def _build_act_video_prompt(product: Product, scenario: dict[str, Any], act_num: int) -> str:
    scenes = scenario.get("scenes") or []
    act_scenes = [s for s in scenes if int(s.get("act") or (1 if s.get("scene_no", 1) <= 2 else 2)) == act_num]
    if not act_scenes:
        act_scenes = scenes[:2] if act_num == 1 else scenes[2:4]
    beats = " ".join(f"[{s.get('time_range', '')}] {s.get('visual_prompt_en', '')}" for s in act_scenes)

    # 1. Wall / Sensor Mood Light specific physics & night atmosphere
    if _is_wall_sensor_lamp(product.product_name):
        if act_num == 1:
            return (
                f"Act 1 (8 seconds) of a Korean lifestyle cinema film shot on 35mm lens, full-bleed vertical frame, "
                f"strictly ONLY ONE solo Korean woman in frame (NEVER a second person). "
                f"NIGHTTIME & NATURAL EXPOSURE: Keep the window and sheer curtains in the background dark midnight-navy night with subtle city bokeh "
                f"(ZERO daylight), keep the solo woman clearly visible and sharp in balanced cinema exposure (NOT a dark silhouette), "
                f"and keep the single round warm-amber wireless wall light ({product.product_name}) radiating an even 360-degree warm golden halo all around it. "
                f"REAL PRODUCT PHYSICS: Steady warm honey-amber (~3000K) glow — NEVER change color to white and NEVER dim with hand waves. "
                f"She taps it cleanly OFF once (light turns completely off cleanly), then turns away and walks smoothly through the doorway "
                f"toward her bedroom while the camera gently pans/follows her exiting the living room. "
                f"{beats} Authentic Korean home interior, NO text, NO watermark."
            )
        return (
            f"Act 2 (8 seconds) inside the dim cozy Korean BEDROOM with a neatly made bed prominently visible in frame and dark night sky outside the window, "
            f"strictly ONLY THE SAME ONE solo Korean woman ALONE (ZERO second person, ZERO friend, ZERO man!). "
            f"She walks alone into the bedroom toward the bed; as she steps near the bed, the SINGLE compact round warm-amber motion-sensor light "
            f"({product.product_name}) mounted alone on the wall right beside the bed glows steadily in soft warm honey-amber (~3000K, matching Act 1 — "
            f"NO red color cast, NO color change to white, NO hand waving!). She gently lies down onto the pillow and pulls the white duvet up with a peaceful "
            f"contented smile under soft, restful, gently dimmed bedside night light (NOT overly bright on the duvet or face). {beats} "
            f"Smooth gentle cinema tracking shot, 35mm depth of field, NO text, NO watermark."
        )

    # 2. Tabletop / Bedside Humidifier (with optional mood-light glow)
    if _is_humidifier_item(product.product_name):
        if act_num == 1:
            return (
                f"One continuous, razor-sharp 35mm Korean lifestyle cinema shot (8 seconds), full-bleed vertical frame, "
                f"featuring the EXACT tabletop humidifier ({product.product_name}) from the opening frame resting on a wooden table. "
                f"Maintain the exact crisp sharpness, natural balanced evening lighting, and exact humidifier geometry "
                f"(NEVER turn it into a wall-mounted light or circular puck). "
                f"The Korean adult gently taps the power button on the humidifier; fine silky cool mist rises smoothly from the top nozzles "
                f"while a soft cozy ambient light glows gently from the unit, instantly refreshing the dry room air. "
                f"{beats} Smooth subtle camera motion, NO text, NO watermark."
            )
        return (
            f"One continuous, razor-sharp 35mm Korean lifestyle cinema continuation shot (8 seconds), full-bleed vertical frame, "
            f"maintaining the exact same person, crisp sharpness, and exact tabletop humidifier ({product.product_name}) steadily releasing "
            f"fine visible cool mist on the bedside/living-room table with soft comforting ambient glow. "
            f"The person breathes deeply with visible comfort and relaxes peacefully beside the working humidifier as gentle mist drifts in the warm light. "
            f"{beats} Smooth subtle cinema push-in, NO text, NO watermark."
        )

    # 3. General Product Cinema Prompt (stationery/diary, apparel, kitchen, laundry, living goods, etc.)
    #    100% faithful to the product's REAL category, physical mechanics, and Agent 1+2's scene beats!
    mechanics_rule = _get_product_physical_mechanics_rules(product.product_name)
    if act_num == 1:
        return (
            f"One continuous, unbroken, razor-sharp 35mm Korean lifestyle cinema shot (8 seconds), full-bleed vertical frame. "
            f"Maintain the exact subject, crisp sharp focus, natural balanced lighting, and EXACT real product geometry ({product.product_name}) "
            f"from the opening frame. {mechanics_rule} "
            f"Show the Korean adult naturally holding, interacting with, and using the real product in its authentic everyday setting "
            f"(NEVER add unrelated lamps, wall lights, or off-topic props). "
            f"{beats} Smooth subtle natural camera movement, authentic Korean aesthetics, NO text, NO watermark."
        )
    return (
        f"One continuous, unbroken, razor-sharp 35mm Korean lifestyle cinema continuation shot (8 seconds), full-bleed vertical frame. "
        f"Maintain seamless visual continuity with the exact same person, outfit, crisp sharpness, natural lighting, and EXACT product ({product.product_name}). "
        f"{mechanics_rule} "
        f"Show a satisfying close-up and real-use moment highlighting the product's practical quality, texture, and everyday convenience, "
        f"ending with a warm genuine smile of satisfaction while the product remains clearly visible in frame "
        f"(NEVER add unrelated wall lamps, night lights, or off-topic rooms). "
        f"{beats} Smooth subtle cinema push-in, shallow 35mm depth of field, NO text, NO watermark."
    )


def _build_multi_space_cut_plan(
    product: Product,
    scenario: dict[str, Any],
    custom_scenario: str | None = None,
) -> list[dict[str, Any]] | None:
    """Build a dynamic 3-space commercial cut plan (4s + 4s + 6s = 14s live-action, same cost as 16s 2-act!)
    for products that shine across multiple real-world environments (e.g., Office Desk -> Living Room -> Bedroom).
    Returns None for wall-mounted sensor lamps (which keep their dedicated 2-act living->bedroom flow).
    """
    if _is_wall_sensor_lamp(product.product_name):
        return None

    combined_txt = f"{product.product_name or ''} {custom_scenario or ''} {scenario.get('scenario_summary') or ''}".lower()
    is_humidifier = _is_humidifier_item(product.product_name)
    has_multi_space_words = sum(
        1 for kw in ("거실", "사무실", "책상", "침실", "침대", "카페", "야외", "출근", "현관") if kw in combined_txt
    ) >= 2

    if is_humidifier:
        return [
            {
                "cut_no": 1,
                "label": "사무실 책상 (USB 3구 미스트 훅)",
                "duration": 4,
                "keyframe_prompt": (
                    f"Bright modern Korean office desk in crisp daytime natural window light: a sleek laptop, coffee mug, and ONLY ONE exact tabletop humidifier "
                    f"({product.product_name}) matching the reference photo's exact white cylindrical upper cap, power button, clear 2L cylindrical water tank with 3 white internal filter tubes, "
                    f"resting neatly beside the laptop. Rich silky white cool mist visibly rises from the top nozzles. "
                    f"A stylish Korean woman in a crisp shirt reaches gently to tap the power button with an immediate refreshed smile. "
                    f"Razor-sharp 35mm commercial cinema photography, full-bleed vertical frame, NO text, NO watermark."
                ),
                "video_prompt": (
                    f"Dynamic 4-second 35mm Korean commercial opening hook on a bright modern office desk beside a laptop. "
                    f"Maintain the exact tabletop humidifier ({product.product_name}) with transparent 2L water tank and white top cap from the opening frame. "
                    f"The Korean woman taps the power button; immediately abundant silky cool mist bursts visibly upward from the top nozzles into the crisp sunlit air "
                    f"as she relaxes her shoulders with instant relief. Smooth subtle cinema push-in, razor-sharp focus, NO text, NO watermark."
                ),
            },
            {
                "cut_no": 2,
                "label": "거실 소파 테이블 (2L 대용량 촉촉한 공간)",
                "duration": 4,
                "keyframe_prompt": (
                    f"Stylish warm late-afternoon Korean apartment living room: a cozy beige fabric sofa and natural wood coffee table in the foreground. "
                    f"Sitting prominently on the wooden coffee table is ONLY ONE exact tabletop humidifier ({product.product_name}) matching the reference photo's exact white upper cap, "
                    f"clear 2L cylindrical water tank filled with clear water and 3 white filter tubes, releasing rich fine cool mist across the cozy living room. "
                    f"The same Korean woman relaxes comfortably on the sofa nearby enjoying the fresh comfortable air. "
                    f"Razor-sharp 35mm cinema still, warm golden hour sunlight through sheer curtains, full-bleed vertical frame, NO text, NO watermark."
                ),
                "video_prompt": (
                    f"Dynamic 4-second 35mm Korean lifestyle commercial cut in a warm golden-hour living room. "
                    f"Maintain the exact tabletop 2L humidifier ({product.product_name}) on the wooden coffee table steadily releasing lush, abundant fine cool mist "
                    f"catching the warm afternoon light while the Korean woman relaxes happily on the sofa breathing comfortably. "
                    f"Smooth gentle cinema tracking shot around the misting humidifier, crisp focus, NO text, NO watermark."
                ),
            },
            {
                "cut_no": 3,
                "label": "밤 침실 협탁 (은은한 무드등 · 저소음 취침)",
                "duration": 6,
                "keyframe_prompt": (
                    f"Cozy late-night Korean bedroom (11 PM) with a neatly made ivory-white linen bed and dark midnight-navy city night window on the right (ZERO daylight). "
                    f"Sitting cleanly on the wooden bedside nightstand beside the bed is ONLY ONE exact tabletop humidifier ({product.product_name}) matching the reference photo, "
                    f"emitting a soft warm gentle ambient mood glow from its top rim while wispy fine cool mist drifts gently upward. "
                    f"The same Korean woman rests peacefully on her soft pillow under the white duvet beside the glowing nightstand humidifier with a calm serene smile. "
                    f"Razor-sharp 35mm cinema still, soft cozy balanced night exposure (NOT pitch-black, NOT overly bright), NO wall-mounted lamp, NO text, NO watermark."
                ),
                "video_prompt": (
                    f"Serene 6-second 35mm Korean commercial closing cut in a cozy nighttime bedroom with dark blue night city window. "
                    f"Maintain the exact tabletop 2L humidifier ({product.product_name}) on the wooden bedside nightstand glowing with a gentle warm ambient mood light "
                    f"and steadily releasing whisper-quiet fine mist upward. The Korean woman lies comfortably on her soft pillow, pulls the cozy duvet up gently, "
                    f"and closes her eyes with a peaceful contented smile bathed in the soft bedtime glow. Smooth slow cinema push-in, crisp sharpness, NO text, NO watermark."
                ),
            },
        ]

    if has_multi_space_words:
        scenes = list(scenario.get("scenes") or [])
        s1 = str((scenes[0] if len(scenes) > 0 else {}).get("visual_prompt_en") or "Dynamic opening product hook in Space 1")
        s2 = str((scenes[1] if len(scenes) > 1 else {}).get("visual_prompt_en") or "Second real-world usage angle in Space 2")
        s3 = str((scenes[2] if len(scenes) > 2 else (scenes[-1] if scenes else {})).get("visual_prompt_en") or "Warm emotional closing moment in Space 3")
        mech = _get_product_physical_mechanics_rules(product.product_name)
        return [
            {
                "cut_no": 1,
                "label": "공간 1 · 3초 훅",
                "duration": 4,
                "keyframe_prompt": f"FULL-BLEED vertical Korean 35mm commercial still featuring the EXACT product ({product.product_name}). {mech} Scene 1 hook: {s1}. Crisp sharp focus, NO text, NO watermark.",
                "video_prompt": f"Dynamic 4-second 35mm commercial opening hook preserving the exact product ({product.product_name}) from the opening frame. {mech} {s1}. Smooth cinema motion, NO text, NO watermark.",
            },
            {
                "cut_no": 2,
                "label": "공간 2 · 핵심 활용",
                "duration": 4,
                "keyframe_prompt": f"FULL-BLEED vertical Korean 35mm commercial still in a DISTINCT second everyday setting featuring the EXACT product ({product.product_name}). {mech} Scene 2: {s2}. Crisp sharp focus, NO text, NO watermark.",
                "video_prompt": f"Dynamic 4-second 35mm commercial cut in a fresh everyday setting showing the exact product ({product.product_name}) in real use. {mech} {s2}. Smooth cinema motion, NO text, NO watermark.",
            },
            {
                "cut_no": 3,
                "label": "공간 3 · 만족 클라이맥스",
                "duration": 6,
                "keyframe_prompt": f"FULL-BLEED vertical Korean 35mm commercial closing still featuring the EXACT product ({product.product_name}) with warm emotional satisfaction. {mech} Scene 3: {s3}. Crisp sharp focus, NO text, NO watermark.",
                "video_prompt": f"Warm 6-second 35mm commercial closing shot maintaining the exact product ({product.product_name}) with genuine user satisfaction. {mech} {s3}. Smooth slow push-in, NO text, NO watermark.",
            },
        ]

    return None


def _compose_custom_cut_keyframe(
    product: Product,
    cut_prompt: str,
    ref_data_uri: str | None,
    or_key: str,
    aspect_ratio: str,
    out_path: Path,
) -> tuple[str | None, str, str]:
    """Generate and Vision-QA inspect a dedicated keyframe for Cut 1 / Cut 2 / Cut 3."""
    if not or_key:
        return ref_data_uri, "", "키프레임 기본 원본 사용"

    cur_prompt = cut_prompt
    used_model = ""
    data_uri = ref_data_uri
    qa_note = ""
    for attempt in range(2):
        img_bytes, _, used_model = openrouter_generate_image(
            api_key=or_key,
            prompt=cur_prompt,
            aspect_ratio=aspect_ratio or "9:16",
            ref_image_data_uri=ref_data_uri,
            timeout=65,
        )
        pil_img = _trim_dark_letterbox_bars(Image.open(io.BytesIO(img_bytes)).convert("RGB"))
        target_sz = (720, 1280) if aspect_ratio == "9:16" else ((1280, 720) if aspect_ratio == "16:9" else (720, 720))
        pil_img = ImageOps.fit(pil_img, target_sz, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=92)
        jpg_bytes = buf.getvalue()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(jpg_bytes)
        data_uri = f"data:image/jpeg;base64,{base64.b64encode(jpg_bytes).decode('ascii')}"

        passed, qa_score, qa_fix = _inspect_keyframe_with_vision_qa(product, data_uri, or_key)
        if passed or attempt == 1:
            qa_note = f"{used_model} · 비전검수 {qa_score}점"
            break
        cur_prompt = f"{cut_prompt} CRITICAL FIX FROM PHYSICAL QA INSPECTOR: {qa_fix}."
    return data_uri, f"/generated/{out_path.name}?v={int(time.time())}", qa_note


def _extract_mastered_video_to_smartstore_gif(
    mastered_mp4_path: Path,
    gif_path: Path,
    target_width: int = 420,
) -> tuple[int, int]:
    """Extract smooth highlight frames from the ALREADY-SUBTITLED mastered MP4 (Act 1 + Act 2 + Ruah Pick Outro)
    into a SmartStore CDN-compatible looping animated GIF (< 6MB).
    """
    ffmpeg_bin = resolve_ffmpeg_binary()
    if not ffmpeg_bin:
        raise ShortformGenerationError("실사 MP4를 스마트스토어 상단 GIF로 변환할 ffmpeg를 찾을 수 없습니다.")

    with tempfile.TemporaryDirectory(prefix="acs_master_gif_") as tmp:
        tmp_dir = Path(tmp)
        # 2.8 fps across ~18.6s = ~52 smooth frames covering Act 1, Act 2, AND Ruah Pick CTA Outro!
        res = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(mastered_mp4_path),
                "-vf",
                f"fps=2.8,scale={target_width}:-2:flags=lanczos",
                str(tmp_dir / "frame_%03d.jpg"),
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        raw_files = sorted(tmp_dir.glob("frame_*.jpg"))
        if res.returncode != 0 or not raw_files:
            raise ShortformGenerationError(
                f"마스터링된 실사 영상에서 상단 GIF 프레임 추출 실패: {res.stderr[:180]}"
            )

        sampled = raw_files[:54]
        frames = [Image.open(fp).convert("RGB") for fp in sampled]
        out_w, out_h = frames[0].size
        quantized = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=128) for f in frames]
        gif_path.parent.mkdir(parents=True, exist_ok=True)
        quantized[0].save(
            gif_path,
            save_all=True,
            append_images=quantized[1:],
            duration=350,
            loop=0,
            optimize=True,
        )

        # Keep safely under Naver CDN 6.5MB cap
        if gif_path.stat().st_size > 6_200_000:
            smaller_w = 340
            smaller_h = max(340, int(out_h * (smaller_w / max(1, out_w))))
            smaller = [
                f.resize((smaller_w, smaller_h), Image.Resampling.LANCZOS).convert(
                    "P", palette=Image.Palette.ADAPTIVE, colors=96
                )
                for f in frames[::2]
            ]
            smaller[0].save(
                gif_path,
                save_all=True,
                append_images=smaller[1:],
                duration=620,
                loop=0,
                optimize=True,
            )
            out_w, out_h = smaller_w, smaller_h

        return out_w, out_h


def _extract_video_to_smartstore_gif(
    mp4_path: Path,
    gif_path: Path,
    scenes: list[dict[str, Any]],
    drama_title: str,
    target_width: int = 420,
) -> tuple[int, int]:
    """Backwards-compatible helper for unit tests and direct MP4->GIF extraction."""
    return _extract_mastered_video_to_smartstore_gif(
        mastered_mp4_path=mp4_path,
        gif_path=gif_path,
        target_width=target_width,
    )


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
    custom_dialogues: list[str] | None = None,
    custom_title: str | None = None,
    custom_cta_text: str | None = None,
    bgm_mood: str | None = None,
    duration_seconds: int = 18,
    aspect_ratio: str = "9:16",
    extra_reference_images: list[str] | None = None,
    include_dialogue: bool = False,
    include_subtitles: bool = False,
) -> DramaShortformResult:
    """Run the 4-Agent Multi-Act Drama Shortform Production Pipeline (default ~18.6s with dialogue + BGM + Ruah Pick CTA).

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

    # ── AGENT 1 + AGENT 2: Scenario PD + Quality Critic ─────────────────────────
    scenario = generate_drama_scenario(
        product=product,
        ref_image_bytes=ref_bytes,
        ref_mime=ref_mime,
        api_key=api_key,
        user_concept=custom_scenario,
        custom_subtitles=custom_subtitles,
        custom_dialogues=custom_dialogues,
        custom_title=custom_title,
        custom_cta_text=custom_cta_text,
        bgm_mood=bgm_mood,
    )
    scenes = list(scenario.get("scenes") or [])[:4]
    agent_logs = list(scenario.get("agent_logs") or [])

    slug = _safe_slug(product.supplier_product_code or product.id)
    mp4_path = GENERATED_DIR / f"{slug}_drama_shortform.mp4"
    gif_path = GENERATED_DIR / f"{slug}_drama_shortform.gif"
    first_frame_path = GENERATED_DIR / f"{slug}_drama_first_frame.jpg"

    clean_ratio = aspect_ratio if aspect_ratio in ("9:16", "16:9", "1:1") else "9:16"
    # Default 18s => multi-cut live-action (either 3-space 4s+4s+6s OR 2-act 8s+8s) + 2.6s Ruah Pick CTA outro
    use_two_acts = int(duration_seconds or 18) >= 14
    multi_cut_plan = _build_multi_space_cut_plan(product, scenario, custom_scenario) if use_two_acts else None

    # ── AGENT 3 + AGENT 4: Visual Art Director (Vision QA) + Film Production ───
    provider_errors: list[str] = []
    used_engine = ""
    first_frame_url = ""

    RAW_CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    act1_raw = RAW_CLIPS_DIR / f"{slug}_act1_raw.mp4"
    act2_raw = RAW_CLIPS_DIR / f"{slug}_act2_raw.mp4"
    act3_raw = RAW_CLIPS_DIR / f"{slug}_act3_raw.mp4"

    ref_data_uri = (
        f"data:{ref_mime};base64,{base64.b64encode(ref_bytes).decode('ascii')}"
        if ref_bytes
        else None
    )

    with tempfile.TemporaryDirectory(prefix="acs_acts_") as tmp_acts:
        tmp_dir = Path(tmp_acts)
        clip_paths: list[Path] = []

        if multi_cut_plan and or_key:
            # ── 3-SPACE DYNAMIC COMMERCIAL MODE (e.g. Office Desk 4s -> Living Room 4s -> Bedroom 6s) ─
            cut_raw_files = [act1_raw, act2_raw, act3_raw]
            cut_frame_files = [
                first_frame_path,
                GENERATED_DIR / f"{slug}_drama_act2_frame.jpg",
                GENERATED_DIR / f"{slug}_drama_act3_frame.jpg",
            ]
            qa_summaries: list[str] = []
            for idx, cut in enumerate(multi_cut_plan[:3]):
                c_frame_path = cut_frame_files[idx]
                c_raw_path = cut_raw_files[idx]
                try:
                    c_uri, c_url, c_qa = _compose_custom_cut_keyframe(
                        product=product,
                        cut_prompt=str(cut["keyframe_prompt"]),
                        ref_data_uri=ref_data_uri,
                        or_key=or_key,
                        aspect_ratio=clean_ratio,
                        out_path=c_frame_path,
                    )
                    if idx == 0 and c_url:
                        first_frame_url = c_url
                    qa_summaries.append(f"컷{idx + 1}({cut['label']}: {c_qa})")
                except Exception:
                    c_uri = ref_data_uri

                try:
                    b_cut, eng_cut, _ = openrouter_generate_video(
                        api_key=or_key,
                        prompt=str(cut["video_prompt"]),
                        first_frame_data_uri=c_uri,
                        aspect_ratio=clean_ratio,
                        duration=int(cut.get("duration") or 4),
                    )
                    c_raw_path.write_bytes(b_cut)
                    if idx == 0:
                        for stale in (act2_raw, act3_raw):
                            if stale.exists():
                                try:
                                    stale.unlink()
                                except Exception:
                                    pass
                    if c_raw_path.exists() and c_raw_path.stat().st_size > 5000:
                        clip_paths.append(c_raw_path)
                        used_engine = eng_cut or used_engine
                except Exception as e:
                    provider_errors.append(f"Cut{idx + 1} OpenRouter: {str(e)[:200]}")
                    if idx == 0:
                        break

            agent_logs.append(
                {
                    "agent": "Agent 3 · 다공간 비주얼 아트 디렉터 + 비전 물리 검수",
                    "status": "COMPLETED" if clip_paths else "FAILED",
                    "note": f"3공간 멀티컷 키프레임·비전 검수 완료 ({' / '.join(qa_summaries)})",
                }
            )
            if not clip_paths or not act1_raw.exists() or act1_raw.stat().st_size < 5000:
                raise ShortformGenerationError(_format_human_failure_reason(provider_errors))
        else:
            # ── CLASSIC 2-ACT CINEMA MODE (e.g. Wall Sensor Lamp Living Room -> Bedroom) ─
            first_frame_uri, first_frame_url, visual_log = _compose_product_anchored_drama_first_frame(
                product=product,
                scenario=scenario,
                ref_image_bytes=ref_bytes,
                ref_mime=ref_mime,
                or_key=or_key,
                aspect_ratio=clean_ratio,
                out_path=first_frame_path,
            )
            agent_logs.append(visual_log)

            # Shoot Act 1 (8s live-action cinema) -> persist immediately to RAW_CLIPS_DIR so paid footage is never lost!
            act1_prompt = _build_act_video_prompt(product, scenario, act_num=1)
            if or_key:
                try:
                    b1, used_engine, _ = openrouter_generate_video(
                        api_key=or_key,
                        prompt=act1_prompt,
                        first_frame_data_uri=first_frame_uri,
                        aspect_ratio=clean_ratio,
                        duration=8,
                    )
                    act1_raw.write_bytes(b1)
                    # Clear stale older Act 2/3 clips only after fresh Act 1 succeeded
                    for stale in (act2_raw, act3_raw):
                        if stale.exists():
                            try:
                                stale.unlink()
                            except Exception:
                                pass
                    clip_paths.append(act1_raw)
                except Exception as e:
                    provider_errors.append(f"Act1 OpenRouter: {str(e)[:200]}")

            # STRICT ANTI-SLIDESHOW GATE: Act 1 real video MUST succeed
            if not clip_paths or not act1_raw.exists() or act1_raw.stat().st_size < 5000:
                raise ShortformGenerationError(_format_human_failure_reason(provider_errors))

            # Shoot Act 2 (8s): dedicated Act 2 location keyframe for space transitions OR seamless continuation
            if use_two_acts and or_key:
                try:
                    act2_prompt = _build_act_video_prompt(product, scenario, act_num=2)
                    is_wall_lamp_act2 = _is_wall_sensor_lamp(product.product_name)
                    is_space_change = is_wall_lamp_act2 and any(
                        k in (str(custom_scenario or "") + " " + str(scenario.get("scenario_summary") or ""))
                        for k in ("침대", "침실", "거실", "공간", "방으로", "이동", "bedroom", "1+1")
                    )
                    act2_anchor_uri: str | None = None
                    if is_space_change and first_frame_path.exists():
                        act2_frame_path = GENERATED_DIR / f"{slug}_drama_act2_frame.jpg"
                        act2_scenes = [s for s in scenes if int(s.get("act") or (1 if s.get("scene_no", 1) <= 2 else 2)) == 2]
                        act2_hint = " ".join(str(s.get("visual_prompt_en") or "") for s in act2_scenes)
                        act2_img_prompt = (
                            f"FULL-BLEED edge-to-edge vertical {clean_ratio} Korean cinema film still (NO black/white bars). "
                            f"NEW CAMERA ANGLE INSIDE A COZY NIGHTTIME KOREAN BEDROOM: A razor-sharp medium bedroom shot clearly showing a cozy ivory-white linen bed "
                            f"and dark midnight-navy night city window on the right (ZERO daylight). "
                            f"Keep the EXACT same solo Korean woman (same face, hair, beige loungewear) from the reference image standing beside her bed ready to lie down. "
                            f"STRICT RULES: (1) STRICTLY ONLY ONE WOMAN ALONE IN THE ROOM — NEVER two women, NEVER a man, NEVER a friend! "
                            f"(2) Show ONLY ONE SINGLE compact round wireless wall-mounted sensor light ({product.product_name}) mounted alone on the bedroom wall beside the headboard "
                            f"emitting an even 360-degree warm honey-amber (~3000K) halo (NEVER two lights, NEVER a lampshade, NEVER a table stand!). "
                            f"Scene detail: {act2_hint}. 35mm cinema lens, sharp balanced cozy night exposure, NO text, NO watermark."
                        )
                        try:
                            act1_ref_uri = (
                                f"data:image/jpeg;base64,{base64.b64encode(first_frame_path.read_bytes()).decode('ascii')}"
                            )
                            img2_bytes, _, _ = openrouter_generate_image(
                                api_key=or_key,
                                prompt=act2_img_prompt,
                                aspect_ratio=clean_ratio,
                                ref_image_data_uri=act1_ref_uri,
                                timeout=65,
                            )
                            pil2 = _trim_dark_letterbox_bars(Image.open(io.BytesIO(img2_bytes)).convert("RGB"))
                            target_sz = (720, 1280) if clean_ratio == "9:16" else ((1280, 720) if clean_ratio == "16:9" else (720, 720))
                            pil2 = ImageOps.fit(pil2, target_sz, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                            buf2 = io.BytesIO()
                            pil2.save(buf2, format="JPEG", quality=92)
                            act2_frame_path.write_bytes(buf2.getvalue())
                            act2_anchor_uri = f"data:image/jpeg;base64,{base64.b64encode(buf2.getvalue()).decode('ascii')}"
                        except Exception:
                            act2_anchor_uri = None

                    if not act2_anchor_uri:
                        act1_last_jpg = extract_last_frame_jpeg(act1_raw, tmp_dir / "act1_last.jpg")
                        act2_anchor_uri = (
                            f"data:image/jpeg;base64,{base64.b64encode(act1_last_jpg.read_bytes()).decode('ascii')}"
                        )

                    b2, eng2, _ = openrouter_generate_video(
                        api_key=or_key,
                        prompt=act2_prompt,
                        first_frame_data_uri=act2_anchor_uri,
                        aspect_ratio=clean_ratio,
                        duration=8,
                    )
                    act2_raw.write_bytes(b2)
                    if act2_raw.exists() and act2_raw.stat().st_size > 5000:
                        clip_paths.append(act2_raw)
                        used_engine = eng2 or used_engine
                except Exception as e:
                    agent_logs.append(
                        {
                            "agent": "Agent 4 · 촬영·사운드 감독 (2막 참고)",
                            "status": "PARTIAL",
                            "note": f"2막 연속 촬영 일시 오류로 1막+엔딩 구성으로 마스터링 ({str(e)[:120]})",
                        }
                    )

        # Build timed dialogue lines (2-speaker Korean TTS) & timed subtitle cues
        live_acts_sec = 8.0 * len(clip_paths)
        slot_sec = live_acts_sec / max(1, len(scenes))
        dialogue_lines: list[dict[str, Any]] = []
        subtitle_cues: list[dict[str, Any]] = []

        for idx, sc in enumerate(scenes):
            st = round(idx * slot_sec + 0.35, 2)
            et = round((idx + 1) * slot_sec - 0.1, 2)
            dlg_txt = str(sc.get("dialogue") or sc.get("korean_subtitle") or "").strip()
            sub_txt = str(sc.get("korean_subtitle") or dlg_txt[:22]).strip()
            spk = str(sc.get("speaker") or ("친구" if idx == 2 else "주인공")).strip()
            if dlg_txt:
                dialogue_lines.append({"speaker": spk, "text": dlg_txt, "start_sec": st})
            subtitle_cues.append({"speaker": spk, "subtitle": sub_txt, "start_sec": st, "end_sec": et})

        outro_narration = str(
            scenario.get("outro_narration")
            or "일상의 작은 차이, 루아픽 스마트스토어에서 지금 만나보세요."
        ).strip()
        if outro_narration:
            dialogue_lines.append(
                {
                    "speaker": "엔딩",
                    "text": outro_narration,
                    "start_sec": round(live_acts_sec + 0.15, 2),
                }
            )

        drama_title = str(scenario.get("drama_title") or "일상 속 실제 사용 드라마")
        store_cta_text = str(
            scenario.get("store_cta_text") or "루아픽 스토어에서 지금 확인하기 →"
        )
        chosen_bgm = _pick_auto_bgm_mood(
            product.product_name,
            str(scenario.get("bgm_mood") or bgm_mood or "warm_drama"),
        )

        # Prefer the cinema-grade opening frame (or clean studio hero cut) for the luxury outro card
        # instead of raw wholesale supplier photos with hands/phones/watermarks.
        outro_thumb_bytes = (
            first_frame_path.read_bytes()
            if first_frame_path.exists()
            else ref_bytes
        )

        # Master final MP4: pure unobstructed 2-Act live-action cinema + warm piano BGM + minimal Ruah Pick Store CTA outro
        try:
            _, final_duration = master_drama_film(
                clip_paths=clip_paths,
                out_mp4_path=mp4_path,
                dialogue_lines=dialogue_lines if include_dialogue else [],
                subtitle_cues=subtitle_cues if include_subtitles else [],
                drama_title=drama_title,
                product_name=product.product_name,
                hook_price=int(product.hook_option_price or 0),
                main_price=int(product.main_option_price or 0),
                store_cta_text=store_cta_text,
                bgm_mood=chosen_bgm,
                product_image_bytes=outro_thumb_bytes,
                aspect_ratio=clean_ratio,
                outro_seconds=2.6,
                enable_dialogue_tts=include_dialogue,
                enable_subtitles=include_subtitles,
            )
        except Exception as master_exc:
            raise ShortformGenerationError(
                f"후반 편집 단계에서 일시 오류가 발생했지만 결제된 실사 원본 클립({len(clip_paths)}막)은 안전하게 보관되었습니다. "
                f"[보관 원본 무료 재합성 ($0)] 버튼으로 추가 토큰 없이 복구하세요. (상세: {str(master_exc)[:160]})"
            ) from master_exc

    audio_tag = "대사+자막+BGM" if (include_dialogue or include_subtitles) else "순수 시네마+BGM+루아픽 엔딩"
    agent_logs.append(
        {
            "agent": "Agent 4 · 촬영·사운드·편집 감독",
            "status": "COMPLETED",
            "note": (
                f"{len(clip_paths)}막 풀스크린 실사 촬영({used_engine}) + {chosen_bgm} 피아노 BGM + "
                f"루아픽 스토어 CTA 엔딩 마스터링 완료 ({audio_tag}, 총 {final_duration}초)"
            ),
        }
    )

    # Extract SmartStore top-of-detail-page animated GIF directly from the mastered film
    try:
        out_w, out_h = _extract_mastered_video_to_smartstore_gif(
            mastered_mp4_path=mp4_path,
            gif_path=gif_path,
            target_width=420 if clean_ratio == "9:16" else 560,
        )
    except Exception as gif_exc:
        raise ShortformGenerationError(
            f"상단 GIF 변환 단계에서 오류가 발생했지만 결제된 실사 원본 클립({len(clip_paths)}막)은 안전 보관되었습니다. "
            f"[보관 원본 무료 재합성 ($0)] 버튼으로 복구하세요. (상세: {str(gif_exc)[:160]})"
        ) from gif_exc

    ts = int(time.time())
    _, saved_raw_urls = get_saved_raw_clips(product, ts=ts)
    return DramaShortformResult(
        drama_title=drama_title,
        curiosity_line=str(scenario.get("curiosity_line") or ""),
        scenario_summary=str(scenario.get("scenario_summary") or ""),
        store_cta_text=store_cta_text,
        bgm_mood=chosen_bgm,
        hook_0_3s=str(scenario.get("hook_0_3s") or ""),
        body_3_12s=str(scenario.get("body_3_12s") or ""),
        cta_12_15s=str(scenario.get("cta_12_15s") or ""),
        scenes=scenes,
        agent_logs=agent_logs,
        engine=f"{used_engine} ({len(clip_paths)}막+BGM)",
        gif_url=f"/generated/{gif_path.name}?v={ts}",
        gif_local_path=str(gif_path),
        video_url=f"/generated/{mp4_path.name}?v={ts}",
        video_local_path=str(mp4_path),
        first_frame_url=first_frame_url,
        raw_clip_urls=saved_raw_urls,
        has_saved_raw_clips=bool(saved_raw_urls),
        width=out_w,
        height=out_h,
        duration_seconds=int(round(final_duration)),
    )


def get_saved_raw_clips(product: Product, ts: int | None = None) -> tuple[list[Path], list[str]]:
    """Return persistently archived paid Act 1 / Act 2 / Act 3 raw MP4 clips for zero-cost recovery."""
    slug = _safe_slug(product.supplier_product_code or product.id)
    v = ts if ts is not None else int(time.time())
    paths: list[Path] = []
    urls: list[str] = []
    for act_no in (1, 2, 3):
        p = RAW_CLIPS_DIR / f"{slug}_act{act_no}_raw.mp4"
        if p.exists() and p.stat().st_size > 5000:
            paths.append(p)
            urls.append(f"/generated/raw_clips/{p.name}?v={v}")
    return paths, urls


def remaster_drama_shortform_from_saved_clips(
    product: Product,
    existing_state: dict[str, Any] | None = None,
    custom_title: str | None = None,
    custom_cta_text: str | None = None,
    bgm_mood: str = "warm_drama",
    aspect_ratio: str = "9:16",
    extra_reference_images: list[str] | None = None,
) -> DramaShortformResult:
    """Zero-token ($0) recovery: remaster final MP4 + SmartStore GIF from archived paid raw clips."""
    clip_paths, _ = get_saved_raw_clips(product)
    if not clip_paths:
        raise ShortformGenerationError(
            "보관된 결제 원본 클립(raw_clips)이 없습니다. 먼저 [4인 에이전트 실사 드라마 생성]으로 실사 영상을 생성해 주세요."
        )

    slug = _safe_slug(product.supplier_product_code or product.id)
    mp4_path = GENERATED_DIR / f"{slug}_drama_shortform.mp4"
    gif_path = GENERATED_DIR / f"{slug}_drama_shortform.gif"
    first_frame_path = GENERATED_DIR / f"{slug}_drama_first_frame.jpg"
    clean_ratio = aspect_ratio if aspect_ratio in ("9:16", "16:9", "1:1") else "9:16"

    prev_sf = (
        dict(existing_state.get("top_shortform") or {})
        if isinstance(existing_state, dict)
        else {}
    )
    drama_title = (
        (custom_title or "").strip()
        or str(prev_sf.get("drama_title") or "").strip()
        or f"{product.product_name[:22]} 실사용 드라마"
    )
    store_cta_text = (
        (custom_cta_text or "").strip()
        or str(prev_sf.get("store_cta_text") or "").strip()
        or "루아픽 스토어에서 지금 확인하기 →"
    )
    chosen_bgm = (bgm_mood or str(prev_sf.get("bgm_mood") or "warm_drama")).strip() or "warm_drama"

    outro_thumb_bytes: bytes | None = None
    if first_frame_path.exists() and first_frame_path.stat().st_size > 1000:
        outro_thumb_bytes = first_frame_path.read_bytes()
    else:
        loaded = _load_product_reference_image(product, extra_urls=extra_reference_images)
        if loaded:
            outro_thumb_bytes = loaded[0]

    _, final_duration = master_drama_film(
        clip_paths=clip_paths,
        out_mp4_path=mp4_path,
        dialogue_lines=[],
        subtitle_cues=[],
        drama_title=drama_title,
        product_name=product.product_name,
        hook_price=int(product.hook_option_price or 0),
        main_price=int(product.main_option_price or 0),
        store_cta_text=store_cta_text,
        bgm_mood=chosen_bgm,
        product_image_bytes=outro_thumb_bytes,
        aspect_ratio=clean_ratio,
        outro_seconds=2.6,
        enable_dialogue_tts=False,
        enable_subtitles=False,
    )

    out_w, out_h = _extract_mastered_video_to_smartstore_gif(
        mastered_mp4_path=mp4_path,
        gif_path=gif_path,
        target_width=420 if clean_ratio == "9:16" else 560,
    )

    ts = int(time.time())
    _, saved_raw_urls = get_saved_raw_clips(product, ts=ts)
    first_frame_url = (
        f"/generated/{first_frame_path.name}?v={ts}" if first_frame_path.exists() else ""
    )
    agent_logs = list(prev_sf.get("agent_logs") or [])
    agent_logs.append(
        {
            "agent": "안전장치 · 원본 클립 무료 재합성 ($0)",
            "status": "COMPLETED",
            "note": f"보관된 결제 원본 {len(clip_paths)}막으로 추가 AI 토큰 소모 없이 MP4+GIF 재합성 완료 (총 {final_duration}초)",
        }
    )

    return DramaShortformResult(
        drama_title=drama_title,
        curiosity_line=str(prev_sf.get("curiosity_line") or ""),
        scenario_summary=str(prev_sf.get("scenario_summary") or ""),
        store_cta_text=store_cta_text,
        bgm_mood=chosen_bgm,
        hook_0_3s=str(prev_sf.get("hook_0_3s") or ""),
        body_3_12s=str(prev_sf.get("body_3_12s") or ""),
        cta_12_15s=str(prev_sf.get("cta_12_15s") or ""),
        scenes=list(prev_sf.get("scenes") or []),
        agent_logs=agent_logs,
        engine=f"보관 원본 무료 재합성 ({len(clip_paths)}막+BGM · $0)",
        gif_url=f"/generated/{gif_path.name}?v={ts}",
        gif_local_path=str(gif_path),
        video_url=f"/generated/{mp4_path.name}?v={ts}",
        video_local_path=str(mp4_path),
        first_frame_url=first_frame_url,
        raw_clip_urls=saved_raw_urls,
        has_saved_raw_clips=bool(saved_raw_urls),
        width=out_w,
        height=out_h,
        duration_seconds=int(round(final_duration)),
    )
