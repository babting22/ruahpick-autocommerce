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


def _trim_and_validate_panel(
    block_arr: np.ndarray,
    max_white_ratio: float = 0.42,
) -> Image.Image | None:
    """Trim white left/right/top/bottom margins and reject text-heavy or skinny panels."""
    non_white = (block_arr < 244).any(axis=2)
    rows = np.where(non_white.any(axis=1))[0]
    cols = np.where(non_white.any(axis=0))[0]
    if len(rows) < 280 or len(cols) < 280:
        return None

    trimmed = block_arr[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1, :]
    th, tw, _ = trimmed.shape
    aspect = tw / max(1, th)
    if aspect < 0.55 or aspect > 2.4:
        return None

    white_ratio = float(np.mean(np.all(trimmed > 245, axis=2)))
    if white_ratio > max_white_ratio:
        return None

    # Require rich photographic color/texture variance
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

    settings = get_settings()
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        return existing

    code = _safe_code(product_code)
    ref_bytes = download_image_bytes(hero_image_url) if hero_image_url else None
    ref_img = Image.open(io.BytesIO(ref_bytes)).convert("RGB") if ref_bytes else None

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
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
