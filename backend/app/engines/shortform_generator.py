"""Drama-Style Product Shortform Auto-Generator (shortform_generator.py).

Generates a curiosity-driven mini K-drama shortform video & animated SmartStore top GIF
where the real product (reflecting actual supplier image/packaging) naturally appears inside
an everyday relatable story—never a hard-sell ad—so viewers feel compelled to buy.

Engines (in priority order):
1. Gemini Omni 1.2 Flash (`gemini-omni-1.2-flash`, official google-genai Interactions API R2V)
   -> produces real MP4 drama video from the actual product reference image, then extracts
      smooth frames + Korean drama subtitles into a SmartStore-ready animated GIF.
2. 4-Scene AI Photorealistic Drama Storyboard (`OpenRouter` or `Gemini` image models with
   actual product reference image attached) -> renders smooth Ken Burns camera motion +
   crossfade transitions + Korean drama subtitles into an animated GIF (and MP4 via ffmpeg).

Strict Fail-Safe Policy:
- NEVER silently degrades to static supplier thumbnails and pretends shortform succeeded.
- If all AI video/image generation providers fail (e.g., HTTP 402 depleted credits, missing API
  keys, quota exceeded), raises `ShortformGenerationError` with an actionable Korean message
  so the sequential approval queue holds SmartStore live publishing and shows the exact reason.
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
)
from app.config import WORKSPACE_ROOT, get_settings
from app.db.models import Product

GENERATED_DIR = WORKSPACE_ROOT / "frontend" / "public" / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)


class ShortformGenerationError(RuntimeError):
    """Raised when drama shortform generation fails and SmartStore live publish MUST be held."""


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
    hook_0_3s: str
    body_3_12s: str
    cta_12_15s: str
    scenes: list[dict[str, Any]] = field(default_factory=list)
    engine: str = ""
    gif_url: str = ""
    gif_local_path: str = ""
    video_url: str = ""
    video_local_path: str = ""
    width: int = 640
    height: int = 640
    duration_seconds: int = 12

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_slug(code: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]+", "_", (code or "item").strip())[:48] or "item"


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


def _load_product_reference_image(product: Product) -> tuple[bytes, str] | None:
    """Load the actual product photo (reflecting real shape/packaging) from local disk or URL."""
    urls = list(product.image_urls or [])
    for url in urls:
        if not url:
            continue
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
    """Domain-aware fallback drama script structure (used only for scenario text when LLM text fails)."""
    name = (product.product_name or "생활용품").strip()
    lower = name.lower()

    if any(k in lower for k in ["다이어리", "속지", "노트", "달력", "플래너"]):
        title = "회의 끝난 뒤 동료가 자꾸 물어본 그 다이어리"
        curiosity = "“어? 그 속지 구성 너무 깔끔한데 어디서 샀어?”"
        scenes = [
            DramaScene(
                1,
                "0~3초",
                "일정은 쌓이는데 자꾸 꼬이던 월요일 아침...",
                "바쁜 카페 테이블, 메모지가 흩어져 한숨 쉬는 직장인",
                f"Cinematic K-drama shot in a sunlit Korean cafe morning. A young Korean office worker looks slightly stressed over messy sticky notes on a wooden table. Shallow depth of field, warm natural window light, realistic film look, no text.",
            ),
            DramaScene(
                2,
                "3~7초",
                "가방에서 자연스럽게 꺼낸 오늘의 비밀 아이템",
                "실제 상품 패키지에서 꺼내 테이블 위에 펼치는 장면",
                f"Cinematic K-drama medium shot of the Korean protagonist naturally taking out and opening the exact product shown in the reference image ({name}) with its real design and packaging details on the warm wooden desk. Natural lifestyle moment, no text or watermarks.",
            ),
            DramaScene(
                3,
                "7~11초",
                "“어? 그거 구성 진짜 깔끔하다, 어디 거야?”",
                "옆자리 동료가 호기심 가득한 눈빛으로 다가오는 순간",
                f"Close-up K-drama lifestyle shot of the exact product from the reference image ({name}) in active daily use while a friend leans in curiously admiring it. Crisp tactile details, warm cinematic bokeh, authentic Korean everyday mood, no text.",
            ),
            DramaScene(
                4,
                "11~15초",
                "하루가 정리되니까 표정부터 달라지네 ✨",
                "여유롭게 커피를 마시며 미소 짓는 엔딩",
                f"Warm cinematic K-drama closing shot. The Korean protagonist smiles calmly beside the exact product from the reference image ({name}) neatly placed next to a coffee cup. Golden afternoon light, aspirational cozy lifestyle, no text.",
            ),
        ]
    elif any(k in lower for k in ["빨래", "건조대", "옷걸이", "행거", "세탁"]):
        title = "좁은 원룸 친구 집 보고 깜짝 놀란 이유"
        curiosity = "“아니 속옷이랑 양말을 이렇게 깔끔하게 말린다고?”"
        scenes = [
            DramaScene(
                1,
                "0~3초",
                "빨래 널 때마다 자리 부족해서 스트레스받던 날...",
                "좁은 베란다에서 양말과 속옷을 둘 곳 없어 고민하는 자취생",
                "Cinematic K-drama slice-of-life shot in a bright Korean apartment balcony. A young Korean woman holds a laundry basket looking puzzled at limited drying space. Soft natural daylight, film grain, no text.",
            ),
            DramaScene(
                2,
                "3~7초",
                "툭 걸기만 했는데 공간이 두 배로 넓어졌다",
                "실제 상품과 동일한 건조대/행거를 자연스럽게 거는 장면",
                f"Cinematic K-drama medium shot of a Korean person effortlessly hanging and clipping socks onto the exact product shown in the reference image ({name}), preserving its exact shape, color, and structure in a sunlit Korean home. No text.",
            ),
            DramaScene(
                3,
                "7~11초",
                "“어? 이거 생각보다 엄청 탄탄하네, 링크 좀!”",
                "놀러 온 친구가 집게 고정력과 깔끔한 정리에 감탄하는 컷",
                f"Close-up cinematic lifestyle shot showing the exact product from the reference image ({name}) neatly holding freshly washed garments in breezy sunlight as a friend reacts with impressed curiosity. No text.",
            ),
            DramaScene(
                4,
                "11~15초",
                "작은 도구 하나로 집안 분위기가 달라지는 순간",
                "햇살 아래 깔끔하게 정리된 공간을 보며 만족하는 엔딩",
                f"Warm sunlit Korean apartment interior closing shot with the exact product from the reference image ({name}) neatly hung, creating a tidy airy lifestyle vibe. Cinematic K-drama aesthetic, no text.",
            ),
        ]
    elif any(k in lower for k in ["넥워머", "바라클라바", "방한", "장갑", "핫팩"]):
        title = "영하 5도 새벽 출근길, 유독 여유로운 이유"
        curiosity = "“바람 하나도 안 들어와? 나도 그거 정보 좀!”"
        scenes = [
            DramaScene(
                1,
                "0~3초",
                "칼바람 부는 겨울 아침, 옷깃만 여미던 출근길...",
                "찬바람에 어깨를 잔뜩 움츠린 겨울 아침 거리",
                "Cinematic Korean winter morning drama scene on a crisp city street. A young Korean commuter shivers slightly in cold winter wind with visible breath in morning light. Realistic film cinematography, no text.",
            ),
            DramaScene(
                2,
                "3~7초",
                "주머니에서 꺼내 쓱 착용하자마자 바뀌는 공기",
                "실제 상품과 똑같은 디자인·소재로 자연스럽게 착용하는 장면",
                f"Cinematic K-drama medium shot of a stylish Korean adult naturally putting on the exact product shown in the reference image ({name}), faithfully matching its exact fabric, color, and details outdoors in winter sunlight. No text.",
            ),
            DramaScene(
                3,
                "7~11초",
                "“어? 그거 디자인도 깔끔한데 엄청 따뜻해 보인다!”",
                "함께 라이딩·산책하던 친구가 반사디테일과 착용감을 보고 물어보는 순간",
                f"Dynamic cinematic K-drama outdoor lifestyle shot of two Korean friends walking or cycling along a winter riverside path; one wears the exact product from the reference image ({name}) comfortably while the friend looks over curiously. No text.",
            ),
            DramaScene(
                4,
                "11~15초",
                "올겨울 외출이 기다려지는 작은 차이",
                "따뜻하고 편안한 미소로 겨울 거리를 걷는 엔딩",
                f"Warm golden-hour winter K-drama closing portrait of the Korean protagonist smiling comfortably wearing the exact product from the reference image ({name}). Cinematic bokeh, no text.",
            ),
        ]
    else:
        title = "집에 놀러 온 친구가 바로 검색해 본 아이템"
        curiosity = "“어? 그거 뭐야, 나도 하나 사고 싶은데!”"
        scenes = [
            DramaScene(
                1,
                "0~3초",
                "매일 겪던 사소한 불편함, 그냥 참고 계셨나요?",
                "일상 속에서 살짝 불편함을 느끼는 자연스러운 도입 장면",
                "Cinematic K-drama everyday lifestyle opening shot in a cozy modern Korean home. A young Korean adult pauses with a relatable moment of minor daily inconvenience. Natural soft lighting, film aesthetic, no text.",
            ),
            DramaScene(
                2,
                "3~7초",
                "자연스럽게 꺼내 쓰기 시작하는 바로 그 순간",
                "실제 상품 형태와 패키징이 자연스럽게 등장해 사용하는 모습",
                f"Cinematic K-drama medium shot of a Korean protagonist naturally unboxing and using the exact product shown in the reference image ({name}), faithfully preserving the product's real shape, color, and packaging details in a warm modern Korean room. No text.",
            ),
            DramaScene(
                3,
                "7~11초",
                "“어? 그거 뭐야? 생각보다 훨씬 편해 보이는데!”",
                "옆에서 지켜보던 가족/친구가 궁금해하며 다가오는 반전 컷",
                f"Close-up cinematic lifestyle shot of the exact product from the reference image ({name}) working smoothly in real hands while a companion leans in with genuine curiosity and admiration. Warm bokeh, no text.",
            ),
            DramaScene(
                4,
                "11~15초",
                "한 번 써보면 왜 찾는지 바로 알게 되는 일상템",
                "만족스러운 미소와 함께 공간에 어우러진 엔딩 컷",
                f"Warm cinematic K-drama closing shot featuring the exact product from the reference image ({name}) harmoniously integrated into a stylish Korean living space with a happy subtle smile. No text.",
            ),
        ]

    return {
        "drama_title": title,
        "curiosity_line": curiosity,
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
) -> dict[str, Any]:
    """Generate a 4-scene curiosity-driven K-drama shortform scenario (OpenRouter -> Gemini -> smart fallback)."""
    settings = get_settings()
    prompt = "\n".join(
        [
            "당신은 조회수 100만 회를 만드는 한국 커머스 드라마형 숏폼 PD입니다.",
            "절대 '할인합니다! 지금 사세요!' 같은 뻔한 광고 톤을 쓰지 마세요.",
            "일상 속 공감되는 짧은 드라마 시나리오 안에 아래 실제 상품(첨부 사진의 실제 외형·패키지 포함)이 자연스럽게 등장해,",
            "보는 사람이 '어? 저거 뭐지? 나도 궁금하다' 하고 구매 욕구가 생기도록 4컷(총 12~15초) 드라마 숏폼 시나리오 JSON을 작성하세요.",
            f"- 상품명: {product.product_name}",
            f"- 카테고리: {product.category}",
            f"- 판매가: 단품 {product.hook_option_price:,}원 / 1+1 {product.main_option_price:,}원",
            "반드시 아래 순수 JSON만 출력하세요:",
            "{",
            '  "drama_title": "드라마 숏폼 한 줄 제목 (24자 이내, 광고 느낌 금지)",',
            '  "curiosity_line": "시청자 호기심을 자극하는 드라마 대사 1줄 (따옴표 포함)",',
            '  "hook_0_3s": "0~3초 일상 갈등/공감 오프닝 자막",',
            '  "body_3_12s": "3~12초 상품 자연 등장 및 주변인 호기심 반응 요약",',
            '  "cta_12_15s": "12~15초 은은한 여운 엔딩 자막",',
            '  "scenes": [',
            '    {"scene_no": 1, "time_range": "0~3초", "korean_subtitle": "짧은 드라마 자막(18자 이내)", "narration": "장면 설명", "visual_prompt_en": "Detailed English cinematic K-drama scene prompt (NO text/watermark)"},',
            '    {"scene_no": 2, "time_range": "3~7초", "korean_subtitle": "짧은 드라마 자막(18자 이내)", "narration": "장면 설명", "visual_prompt_en": "English cinematic shot naturally unboxing/using the exact product from the reference image with its actual shape and packaging (NO text/watermark)"},',
            '    {"scene_no": 3, "time_range": "7~11초", "korean_subtitle": "짧은 드라마 자막(18자 이내)", "narration": "장면 설명", "visual_prompt_en": "English close-up K-drama moment of the exact product from the reference image in real use, companion reacting curiously (NO text/watermark)"},',
            '    {"scene_no": 4, "time_range": "11~15초", "korean_subtitle": "짧은 드라마 자막(18자 이내)", "narration": "장면 설명", "visual_prompt_en": "English warm K-drama closing lifestyle shot with the exact product from the reference image (NO text/watermark)"}',
            "  ]",
            "}",
        ]
    )

    ref_data_uri = (
        f"data:{ref_mime};base64,{base64.b64encode(ref_image_bytes).decode('ascii')}"
        if ref_image_bytes
        else None
    )

    # Try OpenRouter first if available, then direct Gemini text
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
            parsed = _parse_json_block(raw)
            if isinstance(parsed.get("scenes"), list) and len(parsed["scenes"]) >= 4:
                return parsed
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
                parsed = _parse_json_block(resp.text)
                if isinstance(parsed.get("scenes"), list) and len(parsed["scenes"]) >= 4:
                    return parsed
        except Exception:
            pass

    return _build_default_drama_scenario(product)


def _draw_drama_subtitle_on_frame(
    frame: Image.Image,
    subtitle: str,
    scene_tag: str,
    drama_title: str,
) -> Image.Image:
    """Overlay clean K-drama cinema letterbox & crisp Korean subtitle bar on a 640x640 frame."""
    canvas = frame.convert("RGBA")
    w, h = canvas.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Top subtle cinema badge bar
    draw.rectangle([(0, 0), (w, 46)], fill=(10, 15, 28, 150))
    f_badge = _load_korean_font(15, bold=True)
    f_title = _load_korean_font(15, bold=False)
    draw.rounded_rectangle([(16, 10), (144, 36)], radius=13, fill=(245, 158, 11, 235))
    draw.text((28, 14), f"DRAMA · {scene_tag}", fill=(15, 23, 42, 255), font=f_badge)
    draw.text((156, 14), drama_title[:24], fill=(241, 245, 249, 240), font=f_title)

    # Bottom gradient cinema subtitle bar
    sub_h = 92
    for dy in range(sub_h):
        alpha = int(205 * ((dy / sub_h) ** 1.15))
        draw.line([(0, h - sub_h + dy), (w, h - sub_h + dy)], fill=(8, 12, 22, alpha))

    f_sub = _load_korean_font(23, bold=True)
    clean_sub = (subtitle or "").strip()
    if clean_sub:
        bbox = draw.textbbox((0, 0), clean_sub, font=f_sub)
        tw = bbox[2] - bbox[0]
        if tw > w - 48:
            f_sub = _load_korean_font(19, bold=True)
            bbox = draw.textbbox((0, 0), clean_sub, font=f_sub)
            tw = bbox[2] - bbox[0]
        tx = max(20, (w - tw) // 2)
        ty = h - 56
        # Soft drop shadow + bright crisp subtitle
        draw.text((tx + 2, ty + 2), clean_sub, fill=(0, 0, 0, 220), font=f_sub)
        draw.text((tx, ty), clean_sub, fill=(255, 255, 255, 255), font=f_sub)

    return Image.alpha_composite(canvas, overlay).convert("RGB")


def _encode_frames_to_gif_and_mp4(
    frames: list[Image.Image],
    durations_ms: list[int],
    gif_path: Path,
    mp4_path: Path | None = None,
) -> tuple[Path, Path | None]:
    """Save optimized looping animated GIF (Naver CDN compatible < 6MB) and optional MP4 via ffmpeg."""
    if not frames:
        raise ShortformGenerationError("숏폼 프레임을 생성하지 못했습니다.")

    # Adaptive palette quantization for crisp colors & compact file size
    quantized = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=160) for f in frames]
    gif_path.parent.mkdir(parents=True, exist_ok=True)
    quantized[0].save(
        gif_path,
        save_all=True,
        append_images=quantized[1:],
        duration=durations_ms,
        loop=0,
        optimize=True,
    )

    # If GIF exceeds 6.5MB, downscale slightly to 520px so Naver Shopping CDN upload never rejects it
    if gif_path.stat().st_size > 6_500_000:
        smaller = [
            f.resize((520, 520), Image.Resampling.LANCZOS).convert(
                "P", palette=Image.Palette.ADAPTIVE, colors=128
            )
            for f in frames
        ]
        smaller[0].save(
            gif_path,
            save_all=True,
            append_images=smaller[1:],
            duration=durations_ms,
            loop=0,
            optimize=True,
        )

    saved_mp4: Path | None = None
    ffmpeg_bin = shutil.which("ffmpeg")
    if mp4_path and ffmpeg_bin:
        try:
            with tempfile.TemporaryDirectory(prefix="acs_sf_mp4_") as tmp:
                tmp_dir = Path(tmp)
                concat_lines: list[str] = []
                for idx, (frame, dur) in enumerate(zip(frames, durations_ms)):
                    fp = tmp_dir / f"f_{idx:03d}.jpg"
                    frame.save(fp, format="JPEG", quality=90)
                    concat_lines.append(f"file '{fp.as_posix()}'")
                    concat_lines.append(f"duration {max(0.08, dur / 1000.0):.3f}")
                concat_lines.append(f"file '{(tmp_dir / f'f_{len(frames)-1:03d}.jpg').as_posix()}'")
                list_file = tmp_dir / "frames.txt"
                list_file.write_text("\n".join(concat_lines), encoding="utf-8")

                res = subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-f",
                        "concat",
                        "-safe",
                        "0",
                        "-i",
                        str(list_file),
                        "-vf",
                        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        "-movflags",
                        "+faststart",
                        str(mp4_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if res.returncode == 0 and mp4_path.exists() and mp4_path.stat().st_size > 1000:
                    saved_mp4 = mp4_path
        except Exception:
            saved_mp4 = None

    return gif_path, saved_mp4


def _try_generate_with_gemini_omni_video(
    product: Product,
    scenario: dict[str, Any],
    ref_image_bytes: bytes | None,
    ref_mime: str,
    gem_key: str,
    mp4_path: Path,
    gif_path: Path,
) -> DramaShortformResult | None:
    """Engine 1: Real AI video generation via Gemini Omni 1.2 Flash (Interactions API R2V)."""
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
            # Poll until ACTIVE
            for _ in range(20):
                meta = client.files.get(name=uploaded.name)
                st = str(getattr(meta, "state", "") or "").upper()
                if "ACTIVE" in st:
                    uploaded = meta
                    break
                if "FAILED" in st:
                    raise RuntimeError("Gemini Files API 이미지 업로드 처리 실패")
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

    scenes = scenario.get("scenes") or []
    beat_desc = " ".join(
        f"Beat {s.get('scene_no')}: {s.get('visual_prompt_en', '')}"
        for s in scenes[:4]
    )
    video_prompt = (
        f"Cinematic 10-second Korean mini-drama lifestyle shortform video featuring the exact product "
        f"and packaging shown in the reference image ({product.product_name}). "
        f"Do NOT make a hard-sell commercial; tell a warm, relatable everyday micro-story where "
        f"the product naturally appears in real human hands and makes viewers curious to own it. "
        f"{beat_desc} Smooth cinematic camera motion, natural Korean home/outdoor lighting, photorealistic, no text overlays."
    )
    input_parts.append({"type": "text", "text": video_prompt})

    interaction = client.interactions.create(
        model="gemini-omni-1.2-flash",
        input=input_parts,
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": "9:16",
            "duration": "10s",
            "resolution": "360p",
        },
    )
    output_video = getattr(interaction, "output_video", None)
    if not output_video or not getattr(output_video, "uri", None):
        raise RuntimeError("Gemini Omni 1.2 Flash 응답에 생성된 영상 URI가 없습니다.")

    video_bytes = client.files.download(file=output_video.uri)
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    mp4_path.write_bytes(video_bytes)

    # Convert real MP4 to SmartStore-ready animated GIF with Korean drama subtitles using ffmpeg
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("MP4를 스마트스토어 상단 애니메이션 GIF로 변환할 ffmpeg가 설치되어 있지 않습니다.")

    with tempfile.TemporaryDirectory(prefix="acs_omni_frames_") as tmp:
        tmp_dir = Path(tmp)
        res = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(mp4_path),
                "-vf",
                "fps=4,scale=540:-2:flags=lanczos",
                str(tmp_dir / "frame_%03d.jpg"),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        raw_frame_files = sorted(tmp_dir.glob("frame_*.jpg"))
        if res.returncode != 0 or not raw_frame_files:
            raise RuntimeError(f"생성된 MP4 프레임 추출 실패: {res.stderr[:200]}")

        total = len(raw_frame_files)
        drama_title = str(scenario.get("drama_title") or "일상 속 실제 사용 숏폼")
        styled_frames: list[Image.Image] = []
        for idx, fp in enumerate(raw_frame_files[:36]):
            sc_idx = min(len(scenes) - 1, int(idx * len(scenes) / max(1, min(total, 36)))) if scenes else 0
            sc = scenes[sc_idx] if scenes else {}
            img = ImageOps.fit(
                Image.open(fp).convert("RGB"),
                (640, 640),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.45),
            )
            styled_frames.append(
                _draw_drama_subtitle_on_frame(
                    img,
                    subtitle=str(sc.get("korean_subtitle") or ""),
                    scene_tag=f"SCENE 0{sc_idx + 1}",
                    drama_title=drama_title,
                )
            )
        _encode_frames_to_gif_and_mp4(
            styled_frames,
            durations_ms=[250] * len(styled_frames),
            gif_path=gif_path,
            mp4_path=None,
        )

    ts = int(time.time())
    return DramaShortformResult(
        drama_title=str(scenario.get("drama_title") or "일상 속 실제 사용 숏폼"),
        curiosity_line=str(scenario.get("curiosity_line") or ""),
        hook_0_3s=str(scenario.get("hook_0_3s") or ""),
        body_3_12s=str(scenario.get("body_3_12s") or ""),
        cta_12_15s=str(scenario.get("cta_12_15s") or ""),
        scenes=scenes,
        engine="gemini-omni-1.2-flash",
        gif_url=f"/generated/{gif_path.name}?v={ts}",
        gif_local_path=str(gif_path),
        video_url=f"/generated/{mp4_path.name}?v={ts}",
        video_local_path=str(mp4_path),
        width=640,
        height=640,
        duration_seconds=10,
    )


def _generate_single_drama_scene_image(
    prompt_en: str,
    ref_image_bytes: bytes | None,
    ref_mime: str,
    or_key: str,
    gem_key: str,
) -> tuple[Image.Image, str]:
    """Generate one photorealistic drama scene image reflecting the real product reference."""
    errors: list[str] = []
    ref_data_uri = (
        f"data:{ref_mime};base64,{base64.b64encode(ref_image_bytes).decode('ascii')}"
        if ref_image_bytes
        else None
    )

    if or_key:
        try:
            raw_b, _, used_model = openrouter_generate_image(
                api_key=or_key,
                prompt=prompt_en,
                aspect_ratio="1:1",
                ref_image_data_uri=ref_data_uri,
                timeout=60,
            )
            return Image.open(io.BytesIO(raw_b)).convert("RGB"), f"openrouter/{used_model}"
        except Exception as e:
            errors.append(f"OpenRouter: {str(e)[:140]}")

    if gem_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=gem_key, http_options=types.HttpOptions(timeout=60_000))
            contents: list[Any] = [prompt_en]
            if ref_image_bytes:
                contents.append(types.Part.from_bytes(data=ref_image_bytes, mime_type=ref_mime))
            for model in ("gemini-2.5-flash-image", "gemini-3.1-flash-image"):
                try:
                    resp = client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
                    )
                    for cand in getattr(resp, "candidates", []) or []:
                        for part in getattr(cand.content, "parts", []) or []:
                            inline = getattr(part, "inline_data", None)
                            if inline and getattr(inline, "data", None):
                                return Image.open(io.BytesIO(inline.data)).convert("RGB"), f"gemini/{model}"
                except Exception as inner_e:
                    errors.append(f"Gemini({model}): {str(inner_e)[:140]}")
                    if "402" in str(inner_e) or "RESOURCE_EXHAUSTED" in str(inner_e):
                        break
        except Exception as e:
            errors.append(f"Gemini: {str(e)[:140]}")

    raise RuntimeError(" / ".join(errors) if errors else "사용 가능한 AI 이미지/영상 키가 설정되지 않았습니다.")


def _animate_drama_scenes_ken_burns(
    scene_images: list[Image.Image],
    scenes_meta: list[dict[str, Any]],
    drama_title: str,
    size: int = 640,
) -> tuple[list[Image.Image], list[int]]:
    """Build smooth Ken Burns zoom/pan + crossfade animated frames from 4 AI drama scenes."""
    frames: list[Image.Image] = []
    durations: list[int] = []
    steps_per_scene = 6

    prepared: list[Image.Image] = [
        ImageOps.fit(img.convert("RGB"), (int(size * 1.12), int(size * 1.12)), method=Image.Resampling.LANCZOS)
        for img in scene_images
    ]

    for s_idx, big_img in enumerate(prepared):
        sc = scenes_meta[s_idx] if s_idx < len(scenes_meta) else {}
        sub = str(sc.get("korean_subtitle") or "")
        bw, bh = big_img.size
        margin_x = bw - size
        margin_y = bh - size

        scene_frames: list[Image.Image] = []
        for step in range(steps_per_scene):
            t = step / max(1, steps_per_scene - 1)
            # Alternate gentle zoom-in & pan directions per scene for cinema feel
            zoom = 1.0 + (0.07 * t if s_idx % 2 == 0 else 0.07 * (1.0 - t))
            crop_w = int(size / zoom)
            crop_h = int(size / zoom)
            cx = bw // 2 + int((t - 0.5) * margin_x * (0.7 if s_idx % 2 == 0 else -0.7))
            cy = bh // 2 + int((t - 0.5) * margin_y * 0.4)
            x0 = max(0, min(bw - crop_w, cx - crop_w // 2))
            y0 = max(0, min(bh - crop_h, cy - crop_h // 2))
            cropped = big_img.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize(
                (size, size), Image.Resampling.LANCZOS
            )
            framed = _draw_drama_subtitle_on_frame(
                cropped,
                subtitle=sub,
                scene_tag=f"SCENE 0{s_idx + 1}",
                drama_title=drama_title,
            )
            scene_frames.append(framed)

        # Crossfade 2 frames from previous scene
        if frames and scene_frames:
            prev_last = frames[-1]
            nxt_first = scene_frames[0]
            for alpha in (0.35, 0.7):
                frames.append(Image.blend(prev_last, nxt_first, alpha))
                durations.append(140)

        for idx_f, sf in enumerate(scene_frames):
            frames.append(sf)
            durations.append(480 if idx_f == len(scene_frames) - 1 else 360)

    return frames, durations


def _format_human_failure_reason(raw_errors: list[str]) -> str:
    joined = " | ".join(raw_errors)
    if "402" in joined or "prepayment credits are depleted" in joined or "insufficient" in joined.lower():
        return (
            "AI 영상/이미지 생성 크레딧이 부족합니다 (HTTP 402). "
            "Gemini AI Studio(https://aistudio.google.com/projects) 또는 "
            "OpenRouter(https://openrouter.ai/settings/credits) 크레딧을 충전한 뒤 [재시도]해 주세요."
        )
    if "401" in joined or "API key" in joined or "키가 설정되지" in joined:
        return (
            "AI API 키가 설정되지 않았거나 유효하지 않습니다. "
            "GEMINI_API_KEY 또는 OPENROUTER_API_KEY 설정을 확인해 주세요."
        )
    return f"드라마 숏폼 생성 실패: {joined[:260]}"


def generate_drama_shortform_for_product(
    product: Product,
    api_key: str | None = None,
) -> DramaShortformResult:
    """Generate a complete drama-style shortform reflecting real product image/packaging.

    Raises ShortformGenerationError on failure so SmartStore live publish is strictly held.
    """
    settings = get_settings()
    or_key = (api_key if is_openrouter_key(api_key) else settings.openrouter_api_key).strip()
    gem_key = (
        api_key if (api_key and not is_openrouter_key(api_key)) else settings.gemini_api_key
    ).strip()

    if not or_key and not gem_key:
        raise ShortformGenerationError(
            "드라마 숏폼 생성을 위한 AI API 키(GEMINI_API_KEY 또는 OPENROUTER_API_KEY)가 설정되지 않았습니다."
        )

    ref_loaded = _load_product_reference_image(product)
    ref_bytes, ref_mime = ref_loaded if ref_loaded else (None, "image/jpeg")

    scenario = generate_drama_scenario(
        product=product,
        ref_image_bytes=ref_bytes,
        ref_mime=ref_mime,
        api_key=api_key,
    )
    scenes = list(scenario.get("scenes") or [])[:4]
    if len(scenes) < 4:
        scenario = _build_default_drama_scenario(product)
        scenes = list(scenario.get("scenes") or [])[:4]

    slug = _safe_slug(product.supplier_product_code or product.id)
    gif_path = GENERATED_DIR / f"{slug}_drama_shortform.gif"
    mp4_path = GENERATED_DIR / f"{slug}_drama_shortform.mp4"

    provider_errors: list[str] = []

    # Engine 1: Try real AI video generation via Gemini Omni 1.2 Flash (when GEMINI_API_KEY & ffmpeg exist)
    if gem_key and shutil.which("ffmpeg"):
        try:
            res = _try_generate_with_gemini_omni_video(
                product=product,
                scenario=scenario,
                ref_image_bytes=ref_bytes,
                ref_mime=ref_mime,
                gem_key=gem_key,
                mp4_path=mp4_path,
                gif_path=gif_path,
            )
            if res is not None:
                return res
        except Exception as e:
            provider_errors.append(f"Gemini Omni Video: {str(e)[:180]}")

    # Engine 2: 4-Scene AI Photorealistic Drama Storyboard (with real product image ref) -> Animated GIF/MP4
    scene_images: list[Image.Image] = []
    used_engine = ""
    for sc in scenes:
        prompt_en = (
            f"{sc.get('visual_prompt_en', '')} "
            f"IMPORTANT: Faithfully show the exact product shape, color, and packaging from the reference image "
            f"({product.product_name}) in natural Korean daily life. Cinematic K-drama photography, zero text, zero watermark."
        ).strip()
        try:
            img, eng = _generate_single_drama_scene_image(
                prompt_en=prompt_en,
                ref_image_bytes=ref_bytes,
                ref_mime=ref_mime,
                or_key=or_key,
                gem_key=gem_key,
            )
            scene_images.append(img)
            used_engine = eng
        except Exception as e:
            provider_errors.append(str(e)[:180])
            break

    if len(scene_images) < 4:
        raise ShortformGenerationError(_format_human_failure_reason(provider_errors))

    drama_title = str(scenario.get("drama_title") or "일상 속 실제 사용 숏폼")
    frames, durations = _animate_drama_scenes_ken_burns(
        scene_images=scene_images,
        scenes_meta=scenes,
        drama_title=drama_title,
        size=640,
    )
    saved_gif, saved_mp4 = _encode_frames_to_gif_and_mp4(
        frames=frames,
        durations_ms=durations,
        gif_path=gif_path,
        mp4_path=mp4_path,
    )

    ts = int(time.time())
    return DramaShortformResult(
        drama_title=drama_title,
        curiosity_line=str(scenario.get("curiosity_line") or ""),
        hook_0_3s=str(scenario.get("hook_0_3s") or ""),
        body_3_12s=str(scenario.get("body_3_12s") or ""),
        cta_12_15s=str(scenario.get("cta_12_15s") or ""),
        scenes=scenes,
        engine=f"{used_engine}+drama_motion",
        gif_url=f"/generated/{saved_gif.name}?v={ts}",
        gif_local_path=str(saved_gif),
        video_url=f"/generated/{saved_mp4.name}?v={ts}" if saved_mp4 else "",
        video_local_path=str(saved_mp4) if saved_mp4 else "",
        width=640,
        height=640,
        duration_seconds=12,
    )
