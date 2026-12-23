"""AI Visual & Lifestyle Scene Image Generator & Smart Panel Extractor.

Provides three layers of visual asset creation for brand-grade detail pages:
1. Per-product AI-generated lookbook & detail assets stored under
   `frontend/public/generated/{safe_code}_look_01.png`, `_look_02.png`, `_detail_01.png`.
2. Gemini / Imagen live image generation (`generate_brand_visuals_with_ai`) using
   the product hero image as a visual reference when GEMINI_API_KEY is configured.
3. Smart horizontal-band photo segmentation (`extract_clean_photo_panels`) for long
   vertical supplier detail strips: splits strictly along solid/white horizontal
   divider bands so individual photos are NEVER sliced mid-frame with top/bottom slivers,
   and filters out text-only blocks.
"""

from __future__ import annotations

import io
from pathlib import Path
import re
import urllib.request
from typing import Any

import numpy as np
from PIL import Image

from app.config import WORKSPACE_ROOT, get_settings

GENERATED_DIR = WORKSPACE_ROOT / "frontend" / "public" / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)


def _safe_code(product_code: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(product_code or "product"))


def get_product_generated_assets(product_code: str) -> dict[str, Any]:
    """Return existing per-product lookbook & detail web URLs if present on disk."""
    code = _safe_code(product_code)
    scene_urls: list[str] = []
    for idx in (1, 2):
        for ext in ("png", "jpg", "jpeg", "webp"):
            candidate = GENERATED_DIR / f"{code}_look_0{idx}.{ext}"
            if candidate.exists() and candidate.stat().st_size > 10_000:
                scene_urls.append(f"/generated/{candidate.name}")
                break

    detail_url: str | None = None
    for ext in ("png", "jpg", "jpeg", "webp"):
        candidate = GENERATED_DIR / f"{code}_detail_01.{ext}"
        if candidate.exists() and candidate.stat().st_size > 10_000:
            detail_url = f"/generated/{candidate.name}"
            break

    return {
        "scene_images": scene_urls,
        "detail_texture_image": detail_url,
    }


def download_image_bytes(url: str, timeout: int = 12) -> bytes | None:
    """Download raw image bytes from a remote URL."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception as e:
        print(f"Image download skipped ({url}): {e}")
        return None


def extract_clean_photo_panels(
    img: Image.Image,
    min_panel_height: int = 360,
    max_white_ratio: float = 0.42,
) -> list[Image.Image]:
    """Split a tall vertical detail image strictly along horizontal white separator bands.

    Guarantees:
    - Never cuts through the middle of a photo (eliminating awkward top/bottom slivers).
    - Trims white outer borders on all four sides of each panel.
    - Filters out text-heavy banners (white pixel ratio > max_white_ratio).
    """
    rgb = img.convert("RGB")
    arr = np.array(rgb)
    h, w, _ = arr.shape

    # Detect rows that are effectively solid white/near-white separators
    row_min = arr.min(axis=2)  # shape (h, w)
    white_row_fraction = (row_min > 244).mean(axis=1)  # shape (h,)
    is_separator = white_row_fraction > 0.94

    # Find contiguous non-separator vertical spans
    panels: list[Image.Image] = []
    in_block = False
    start_y = 0

    for y in range(h):
        if not is_separator[y] and not in_block:
            start_y = y
            in_block = True
        elif is_separator[y] and in_block:
            end_y = y
            in_block = False
            if end_y - start_y >= min_panel_height:
                panel = _trim_and_validate_panel(arr[start_y:end_y, :, :], max_white_ratio)
                if panel is not None:
                    panels.append(panel)

    if in_block and (h - start_y) >= min_panel_height:
        panel = _trim_and_validate_panel(arr[start_y:h, :, :], max_white_ratio)
        if panel is not None:
            panels.append(panel)

    return panels


def _strip_banners_and_text_rows(arr: np.ndarray) -> np.ndarray | None:
    """Strip colored warning banners (e.g. red supplier notice bars) and text-on-white rows.

    Returns the largest contiguous clean photographic vertical block, or None if text-dominant.
    """
    h, w, _ = arr.shape
    if h < 220 or w < 220:
        return None

    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)

    # 1. Detect saturated warning banner rows (e.g. red/crimson/orange/navy notice strips)
    is_red_banner = ((r > 130) & (r - g > 65) & (r - b > 65)).mean(axis=1) > 0.55
    is_dark_banner = ((r < 45) & (g < 45) & (b < 55)).mean(axis=1) > 0.72
    row_min = arr.min(axis=2)
    is_white_sep = (row_min > 242).mean(axis=1) > 0.95

    # 2. Detect Korean/English text lines on white/light background:
    #    Most of the row (> 65%) is bright white (> 235), while dark pixels (< 140) have many
    #    horizontal dark-to-light transitions (glyph strokes).
    bright_frac = (row_min > 232).mean(axis=1)
    dark_mask = arr.mean(axis=2) < 155
    dark_frac = dark_mask.mean(axis=1)
    transitions = np.abs(np.diff(dark_mask.astype(np.int8), axis=1)).sum(axis=1)
    is_text_row = (bright_frac > 0.62) & (dark_frac > 0.01) & (dark_frac < 0.32) & (transitions >= 14)

    # Combine bad rows (separators, red/dark notice banners, text lines)
    bad = is_white_sep | is_red_banner | is_dark_banner | is_text_row

    # Dilate text/banner masks vertically by ±14px so nearby ascenders/descenders/dotted borders get stripped too
    bad_dilated = bad.copy()
    bad_idx = np.where(is_red_banner | is_dark_banner | is_text_row)[0]
    for y in bad_idx:
        bad_dilated[max(0, y - 16) : min(h, y + 17)] = True

    # Find largest clean contiguous photographic span
    best_span = (0, 0)
    in_clean = False
    sy = 0
    for y in range(h):
        if not bad_dilated[y] and not in_clean:
            sy = y
            in_clean = True
        elif bad_dilated[y] and in_clean:
            if y - sy > best_span[1] - best_span[0]:
                best_span = (sy, y)
            in_clean = False
    if in_clean and (h - sy) > (best_span[1] - best_span[0]):
        best_span = (sy, h)

    y0, y1 = best_span
    if y1 - y0 < 260:
        return None
    sub = arr[y0:y1, :, :]

    # Reject if remaining block STILL has too many text-like rows (> 12%)
    sub_min = sub.min(axis=2)
    sub_dark = sub.mean(axis=2) < 155
    sub_trans = np.abs(np.diff(sub_dark.astype(np.int8), axis=1)).sum(axis=1)
    rem_text_ratio = float(
        (((sub_min > 232).mean(axis=1) > 0.62) & (sub_dark.mean(axis=1) > 0.01) & (sub_trans >= 14)).mean()
    )
    if rem_text_ratio > 0.12:
        return None

    return sub


def center_frame_product_image(
    img: Image.Image,
    target_w: int = 860,
    target_h: int = 645,
) -> Image.Image:
    """Center the salient product cleanly inside (target_w, target_h) without clipping edges.

    - For studio/white-background product photos: trims outer whitespace and places the product
      perfectly centered with balanced breathing room on a clean soft-ivory studio canvas.
    - For full-bleed lifestyle scenes: crops centered around the visual subject center of mass.
    """
    rgb = img.convert("RGB")
    arr = np.array(rgb)
    h, w, _ = arr.shape

    # Check if image perimeter is predominantly white/light studio background
    border = np.concatenate(
        [arr[0, :, :], arr[-1, :, :], arr[:, 0, :], arr[:, -1, :]],
        axis=0,
    )
    is_light_studio = float(np.mean(border.min(axis=1) > 235)) > 0.72

    if is_light_studio:
        # Trim outer near-white whitespace to find the exact product bounding box
        non_bg = (arr < 240).any(axis=2)
        ys = np.where(non_bg.any(axis=1))[0]
        xs = np.where(non_bg.any(axis=0))[0]
        if len(ys) >= 40 and len(xs) >= 40:
            crop = rgb.crop((int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1))
        else:
            crop = rgb

        # Place perfectly centered inside a clean, refined off-white studio frame with 10% padding
        canvas = Image.new("RGB", (target_w, target_h), (250, 249, 246))
        avail_w = int(target_w * 0.80)
        avail_h = int(target_h * 0.82)
        scale = min(avail_w / max(1, crop.width), avail_h / max(1, crop.height))
        nw = max(20, int(crop.width * scale))
        nh = max(20, int(crop.height * scale))
        resized = crop.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas.paste(resized, ((target_w - nw) // 2, (target_h - nh) // 2))
        return canvas

    # Full-bleed photographic scene: center crop around foreground/high-contrast subject center of mass
    gray = arr.mean(axis=2)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    energy = gx + gy
    total_e = float(energy.sum()) + 1e-6
    cy = float((energy * np.arange(h)[:, None]).sum() / total_e)
    cx = float((energy * np.arange(w)[None, :]).sum() / total_e)

    target_ratio = target_w / max(1, target_h)
    cur_ratio = w / max(1, h)
    if cur_ratio > target_ratio:
        crop_h = h
        crop_w = int(round(h * target_ratio))
    else:
        crop_w = w
        crop_h = int(round(w / target_ratio))

    x0 = int(round(cx - crop_w / 2))
    y0 = int(round(cy - crop_h / 2))
    x0 = max(0, min(w - crop_w, x0))
    y0 = max(0, min(h - crop_h, y0))
    return rgb.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize(
        (target_w, target_h), Image.Resampling.LANCZOS
    )


def _trim_and_validate_panel(
    block_arr: np.ndarray,
    max_white_ratio: float = 0.38,
) -> Image.Image | None:
    """Trim white margins, strip warning banners & text blocks, and reject text-heavy panels."""
    cleaned = _strip_banners_and_text_rows(block_arr)
    if cleaned is None:
        return None

    non_white = (cleaned < 244).any(axis=2)
    rows = np.where(non_white.any(axis=1))[0]
    cols = np.where(non_white.any(axis=0))[0]
    if len(rows) < 260 or len(cols) < 260:
        return None

    trimmed = cleaned[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1, :]
    th, tw, _ = trimmed.shape
    aspect = tw / max(1, th)
    if aspect < 0.55 or aspect > 2.3:
        return None

    white_ratio = float(np.mean(np.all(trimmed > 245, axis=2)))
    if white_ratio > max_white_ratio:
        return None

    if float(np.std(trimmed)) < 28.0:
        return None

    return Image.fromarray(trimmed)


def generate_brand_visuals_with_ai(
    product_code: str,
    product_name: str,
    hero_image_url: str | None,
    lifestyle_prompts: list[str],
    detail_prompt: str,
) -> dict[str, Any]:
    """Generate bespoke product-matched lifestyle & detail images via Gemini Image API.

    If live API is unavailable or blocked, returns existing on-disk per-product assets.
    """
    existing = get_product_generated_assets(product_code)
    if len(existing["scene_images"]) >= 2 and existing["detail_texture_image"]:
        return existing

    from app.adapters.openrouter import openrouter_generate_image, resolve_ai_provider_and_key

    provider, api_key = resolve_ai_provider_and_key()
    if not api_key:
        return existing

    code = _safe_code(product_code)
    ref_bytes = download_image_bytes(hero_image_url) if hero_image_url else None
    ref_img = Image.open(io.BytesIO(ref_bytes)).convert("RGB") if ref_bytes else None

    try:
        generated_scenes: list[str] = list(existing["scene_images"])
        detail_url: str | None = existing["detail_texture_image"]

        tasks: list[tuple[str, str]] = []
        for idx, p in enumerate(lifestyle_prompts[:2], start=1):
            fname = f"{code}_look_0{idx}.png"
            if not (GENERATED_DIR / fname).exists():
                tasks.append((fname, p))
        detail_fname = f"{code}_detail_01.png"
        if detail_prompt and not (GENERATED_DIR / detail_fname).exists():
            tasks.append((detail_fname, detail_prompt))

        if provider == "openrouter":
            import base64

            ref_uri = (
                f"data:image/jpeg;base64,{base64.b64encode(ref_bytes).decode('ascii')}"
                if ref_bytes
                else None
            )
            for fname, prompt_text in tasks:
                full_p = (
                    f"{prompt_text}. Preserve the exact product design, colors, and pattern from the reference image. "
                    "Full-bleed continuous editorial photograph, zero text, zero borders, zero split panels."
                )
                img_bytes, _mime, _model = openrouter_generate_image(
                    api_key=api_key,
                    prompt=full_p,
                    aspect_ratio="4:3",
                    ref_image_data_uri=ref_uri,
                )
                out_path = GENERATED_DIR / fname
                out_path.write_bytes(img_bytes)
                if "_look_" in fname:
                    generated_scenes.append(f"/generated/{fname}")
                else:
                    detail_url = f"/generated/{fname}"
        else:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            for fname, prompt_text in tasks:
                contents: list[Any] = [
                    f"{prompt_text}. Preserve the exact product design, colors, and pattern from the reference image. "
                    "Full-bleed continuous editorial photograph, zero text, zero borders, zero split panels."
                ]
                if ref_img is not None:
                    contents.append(ref_img)

                resp = client.models.generate_content(
                    model="gemini-2.5-flash-image-preview",
                    contents=contents,
                    config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
                )
                for part in getattr(resp, "parts", []) or []:
                    inline = getattr(part, "inline_data", None)
                    if inline and getattr(inline, "data", None):
                        out_path = GENERATED_DIR / fname
                        out_path.write_bytes(inline.data)
                        if "_look_" in fname:
                            generated_scenes.append(f"/generated/{fname}")
                        else:
                            detail_url = f"/generated/{fname}"
                        break

        return {
            "scene_images": generated_scenes,
            "detail_texture_image": detail_url,
        }
    except Exception as e:
        print(f"AI visual generation skipped/fallback ({product_code}): {e}")
        return existing
