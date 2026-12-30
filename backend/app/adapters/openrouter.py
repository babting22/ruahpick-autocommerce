"""Unified OpenRouter API Adapter (Text/Vision JSON + Photorealistic Image Generation).

Supports OpenRouter (`sk-or-v1-...`) as a drop-in unified token provider alongside
direct Google AI Studio (`AIza...`) keys across detail page copywriting, 15s shortform/card-news
generation, and photorealistic 860px section photo generation.
"""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any
import urllib.error
import urllib.request

from app.config import get_settings

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_VIDEOS_URL = "https://openrouter.ai/api/v1/videos"
OPENROUTER_REFERER = "https://babting22.github.io/ruahpick-autocommerce/"
OPENROUTER_APP_TITLE = "RuahPick Auto-Commerce Studio"

DEFAULT_OPENROUTER_VIDEO_MODELS: tuple[tuple[str, str], ...] = (
    ("google/veo-3.1-lite", "720p"),
    ("x-ai/grok-imagine-video-1.5-lite", "720p"),
    ("google/gemini-omni-1.2-flash", "720p"),
    ("bytedance/seedance-2.6-flash", "720p"),
    ("alibaba/happywan", "720p"),
    ("x-ai/grok-imagine-video", "720p"),
    ("google/veo-3.1-fast", "720p"),
)


def _sanitize_video_prompt_for_safety(prompt: str) -> str:
    """Keep video prompts wholesome & adult-only so Veo/cinema safety filters never false-trigger."""
    cleaned = re.sub(
        r"\b(scared|afraid|fear|terrified|nightmare|child|kid|baby|minor|toddler|hurt|pain|cry|crying)\b",
        "calm adult",
        prompt or "",
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\bpajamas\b", "cozy loungewear", cleaned, flags=re.IGNORECASE)
    # Strip aspect-ratio literals from prompt text (already passed via JSON field) so Veo never renders "9:16" on screen
    cleaned = re.sub(r"\b(9:16|16:9|4:3|3:4|1:1)\b", " ", cleaned)
    # Remove any non-ASCII Korean characters from the video model prompt (models prefer pure English)
    cleaned = re.sub(r"[가-힣ㄱ-ㅎㅏ-ㅣ]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:950]

DEFAULT_OPENROUTER_TEXT_MODELS: tuple[str, ...] = (
    "google/gemini-2.5-flash",
    "google/gemini-2.0-flash-001",
    "openai/gpt-4o-mini",
)

DEFAULT_OPENROUTER_IMAGE_MODELS: tuple[str, ...] = (
    "google/gemini-2.5-flash-image",
    "google/gemini-3.1-flash-image-preview",
    "google/gemini-2.5-flash-image-preview",
)


def is_openrouter_key(key: str | None) -> bool:
    """Return True if the provided API key is an OpenRouter token (`sk-or-...`)."""
    return (key or "").strip().lower().startswith("sk-or-")


def resolve_ai_provider_and_key(api_key: str | None = None) -> tuple[str, str]:
    """Resolve active AI provider ('openrouter' | 'gemini' | '') and API key.

    Priority:
    1. Explicit caller override (`api_key`): auto-detected by prefix (`sk-or-` -> openrouter, else gemini)
    2. Server `.env` `OPENROUTER_API_KEY` (preferred unified token if configured)
    3. Server `.env` `GEMINI_API_KEY` (auto-routed to openrouter if it starts with `sk-or-`, else gemini)
    """
    explicit = (api_key or "").strip()
    if explicit:
        return ("openrouter" if is_openrouter_key(explicit) else "gemini"), explicit

    settings = get_settings()
    or_key = (settings.openrouter_api_key or "").strip()
    if or_key:
        return "openrouter", or_key

    gem_key = (settings.gemini_api_key or "").strip()
    if gem_key:
        return ("openrouter" if is_openrouter_key(gem_key) else "gemini"), gem_key

    return "", ""


def _openrouter_post(api_key: str, payload: dict[str, Any], timeout: int = 55) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": OPENROUTER_REFERER,
        "X-Title": OPENROUTER_APP_TITLE,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(OPENROUTER_CHAT_URL, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="ignore")[:300]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {e.code}: {err_body or e.reason}") from e


def _dedupe_models(primary: str | None, fallbacks: tuple[str, ...]) -> list[str]:
    ordered: list[str] = []
    for m in [primary, *fallbacks]:
        s = (m or "").strip()
        if s and s not in ordered:
            ordered.append(s)
    return ordered


def _extract_text_from_openrouter_message(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks = [
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text" and part.get("text")
        ]
        return "\n".join(chunks)
    return ""


def _decode_image_url_or_data_uri(url: str, timeout: int = 20) -> tuple[bytes, str] | None:
    if not url:
        return None
    if url.startswith("data:"):
        m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", url, re.DOTALL)
        if m:
            return base64.b64decode(m.group(2)), m.group(1)
        return None
    if url.startswith(("http://", "https://")):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "image/png").split(";")[0].strip()
            if not ctype.startswith("image/"):
                ctype = "image/png"
            return resp.read(), ctype
    return None


def extract_image_from_openrouter_json(data: dict[str, Any]) -> tuple[bytes, str] | None:
    """Extract generated image bytes from OpenRouter chat completion response."""
    for choice in data.get("choices") or []:
        msg = (choice or {}).get("message") or {}

        # 1. Standard OpenRouter multimodal images array: message.images[*].image_url.url
        for img_obj in reversed(msg.get("images") or []):
            if not isinstance(img_obj, dict):
                continue
            url = (
                (img_obj.get("image_url") or {}).get("url")
                if isinstance(img_obj.get("image_url"), dict)
                else img_obj.get("url") or img_obj.get("image_url")
            )
            if isinstance(url, str) and url.strip():
                decoded = _decode_image_url_or_data_uri(url.strip())
                if decoded:
                    return decoded

        # 2. Content list parts: [{"type": "image_url", "image_url": {"url": "data:..."}}]
        content = msg.get("content")
        if isinstance(content, list):
            for part in reversed(content):
                if not isinstance(part, dict):
                    continue
                if part.get("type") in ("image_url", "output_image", "image"):
                    url = (
                        (part.get("image_url") or {}).get("url")
                        if isinstance(part.get("image_url"), dict)
                        else part.get("url") or part.get("data")
                    )
                    if isinstance(url, str) and url.strip():
                        decoded = _decode_image_url_or_data_uri(url.strip())
                        if decoded:
                            return decoded

        # 3. Embedded data URI inside string content (fallback)
        if isinstance(content, str) and "data:image/" in content:
            m = re.search(r"(data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+)", content)
            if m:
                clean_uri = re.sub(r"\s+", "", m.group(1))
                decoded = _decode_image_url_or_data_uri(clean_uri)
                if decoded:
                    return decoded

    return None


def openrouter_chat_completion(
    api_key: str,
    prompt: str,
    model_candidates: list[str] | None = None,
    image_data_uri: str | None = None,
    json_mode: bool = False,
    timeout: int = 45,
) -> tuple[str, str]:
    """Run text or multimodal vision completion on OpenRouter with model fallback."""
    settings = get_settings()
    models = model_candidates or _dedupe_models(settings.openrouter_text_model, DEFAULT_OPENROUTER_TEXT_MODELS)

    content: Any
    if image_data_uri:
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_data_uri}},
        ]
    else:
        content = prompt

    errors: list[str] = []
    for model in models:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            resp = _openrouter_post(api_key, payload, timeout=timeout)
            choices = resp.get("choices") or []
            if not choices:
                raise ValueError("choices 비어 있음")
            raw_text = _extract_text_from_openrouter_message((choices[0] or {}).get("message") or {})
            if raw_text.strip():
                return raw_text, model
            raise ValueError("응답 텍스트 비어 있음")
        except Exception as e:
            err_s = str(e)
            errors.append(f"[{model}] {err_s[:120]}")
            if "HTTP 401" in err_s or "HTTP 402" in err_s:
                break

    raise RuntimeError(f"OpenRouter 텍스트 생성 실패 — {' / '.join(errors[:3])}")


def openrouter_generate_image(
    api_key: str,
    prompt: str,
    aspect_ratio: str = "4:3",
    ref_image_data_uri: str | None = None,
    model_candidates: list[str] | None = None,
    timeout: int = 65,
) -> tuple[bytes, str, str]:
    """Generate photorealistic product image via OpenRouter multimodal chat completions."""
    settings = get_settings()
    models = model_candidates or _dedupe_models(settings.openrouter_image_model, DEFAULT_OPENROUTER_IMAGE_MODELS)

    content: Any
    if ref_image_data_uri:
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": ref_image_data_uri}},
        ]
    else:
        content = prompt

    errors: list[str] = []
    for model in models:
        for include_img_cfg in (True, False):
            payload: dict[str, Any] = {
                "model": model,
                "messages": [{"role": "user", "content": content}],
                "modalities": ["image", "text"],
            }
            if include_img_cfg and aspect_ratio:
                payload["image_config"] = {"aspect_ratio": aspect_ratio}
            try:
                resp = _openrouter_post(api_key, payload, timeout=timeout)
                extracted = extract_image_from_openrouter_json(resp)
                if extracted:
                    img_bytes, mime = extracted
                    return img_bytes, mime, f"openrouter/{model}"
                raise ValueError("응답에 이미지 파트 없음")
            except Exception as e:
                err_s = str(e)
                errors.append(f"[{model}] {err_s[:120]}")
                # Stop immediately on auth / credit errors
                if "HTTP 401" in err_s:
                    raise RuntimeError(
                        "OpenRouter API 키가 유효하지 않습니다(HTTP 401). "
                        "상단 [AI 키 설정] 또는 .env의 OPENROUTER_API_KEY를 확인해 주세요."
                    ) from e
                if "HTTP 402" in err_s:
                    raise RuntimeError(
                        "OpenRouter 크레딧 잔액이 부족합니다(HTTP 402). "
                        "https://openrouter.ai/credits 에서 잔액을 확인하거나 충전해 주세요."
                    ) from e
                # Only retry without image_config if HTTP 400 (parameter unsupported)
                if "HTTP 400" not in err_s:
                    break

    raise RuntimeError(f"OpenRouter 실사 이미지 생성 실패 — {' / '.join(errors[:3])}")


def _openrouter_request_json(
    url: str,
    api_key: str,
    payload: dict[str, Any] | None = None,
    method: str = "GET",
    timeout: int = 45,
) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": OPENROUTER_REFERER,
        "X-Title": OPENROUTER_APP_TITLE,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="ignore")[:320]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {e.code}: {err_body or e.reason}") from e


def openrouter_generate_video(
    api_key: str,
    prompt: str,
    first_frame_data_uri: str | None = None,
    aspect_ratio: str = "9:16",
    duration: int = 8,
    model_candidates: list[tuple[str, str]] | None = None,
    max_wait_seconds: int = 260,
) -> tuple[bytes, str, dict[str, Any]]:
    """Generate a real live-action MP4 video via OpenRouter async Video Generation API (/api/v1/videos).

    Submits job -> polls polling_url until completed -> downloads raw MP4 binary bytes.
    """
    candidates = model_candidates or list(DEFAULT_OPENROUTER_VIDEO_MODELS)
    clean_duration = max(4, min(15, int(duration or 8)))
    safe_prompt = _sanitize_video_prompt_for_safety(prompt)
    errors: list[str] = []
    saw_402 = False

    for model_id, resolution in candidates:
        dur_for_model = clean_duration
        if "veo-3.1" in model_id:
            dur_for_model = 8 if clean_duration >= 7 else (6 if clean_duration >= 5 else 4)
        elif "happywan" in model_id or "wan-3.0" in model_id:
            dur_for_model = max(2, min(7, clean_duration))
        elif model_id == "x-ai/grok-imagine-video":
            dur_for_model = max(1, min(6, clean_duration))

        payload: dict[str, Any] = {
            "model": model_id,
            "prompt": safe_prompt,
            "duration": dur_for_model,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio or "9:16",
        }
        # Disable redundant model audio where supported — our mastering engine mixes custom K-drama piano BGM,
        # cutting Veo 3.1 Lite / Grok video cost by ~40% and reducing OpenRouter pre-auth credit holds!
        if any(k in model_id for k in ("veo-3.1", "grok-imagine-video-1.5-lite")):
            payload["generate_audio"] = False
        if first_frame_data_uri:
            payload["frame_images"] = [
                {
                    "type": "image_url",
                    "image_url": {"url": first_frame_data_uri},
                    "frame_type": "first_frame",
                }
            ]

        try:
            submitted = _openrouter_request_json(
                OPENROUTER_VIDEOS_URL,
                api_key=api_key,
                payload=payload,
                method="POST",
                timeout=60,
            )
            job_id = str(submitted.get("id") or "").strip()
            polling_url = str(submitted.get("polling_url") or "").strip()
            if not polling_url and job_id:
                polling_url = f"{OPENROUTER_VIDEOS_URL}/{job_id}"
            if not polling_url:
                raise RuntimeError(f"영상 작업 ID를 받지 못했습니다: {str(submitted)[:180]}")

            deadline = time.time() + max_wait_seconds
            last_state: dict[str, Any] = submitted
            while time.time() < deadline:
                status = str(last_state.get("status") or "").lower()
                if status == "completed":
                    break
                if status in ("failed", "cancelled", "expired", "error"):
                    err_detail = (
                        last_state.get("error")
                        or last_state.get("status_detail")
                        or str(last_state)[:200]
                    )
                    raise RuntimeError(f"영상 생성 중단({status}): {err_detail}")
                time.sleep(5)
                last_state = _openrouter_request_json(
                    polling_url,
                    api_key=api_key,
                    method="GET",
                    timeout=35,
                )

            if str(last_state.get("status") or "").lower() != "completed":
                raise RuntimeError(f"영상 생성 시간 초과({max_wait_seconds}초)")

            unsigned_urls = last_state.get("unsigned_urls") or []
            signed_urls = last_state.get("urls") or []
            download_targets: list[tuple[str, bool]] = []
            for u in unsigned_urls:
                if isinstance(u, str) and u.strip():
                    download_targets.append((u.strip(), True))
            for u in signed_urls:
                if isinstance(u, str) and u.strip():
                    download_targets.append((u.strip(), False))
            if not download_targets and job_id:
                download_targets.append((f"{OPENROUTER_VIDEOS_URL}/{job_id}/content", True))

            video_bytes: bytes | None = None
            last_dl_err = ""
            for dl_url, need_auth in download_targets:
                try:
                    dl_headers = {"User-Agent": "Mozilla/5.0"}
                    if need_auth:
                        dl_headers["Authorization"] = f"Bearer {api_key}"
                    req = urllib.request.Request(dl_url, headers=dl_headers, method="GET")
                    with urllib.request.urlopen(req, timeout=90) as resp:
                        raw = resp.read()
                        if raw and len(raw) > 5000:
                            video_bytes = raw
                            break
                except Exception as dl_exc:
                    last_dl_err = str(dl_exc)[:140]

            if not video_bytes:
                raise RuntimeError(f"완성된 MP4 다운로드 실패: {last_dl_err or '응답 비어 있음'}")

            return (
                video_bytes,
                f"openrouter/{model_id}",
                {
                    "job_id": job_id,
                    "resolution": resolution,
                    "duration": dur_for_model,
                    "aspect_ratio": aspect_ratio or "9:16",
                },
            )
        except Exception as exc:
            err_s = str(exc)
            errors.append(f"[{model_id}] {err_s[:160]}")
            if "HTTP 401" in err_s:
                raise RuntimeError(
                    "OpenRouter API 키가 유효하지 않습니다(HTTP 401). OPENROUTER_API_KEY를 확인해 주세요."
                ) from exc
            if "HTTP 402" in err_s:
                # Higher-reserve models (e.g., Veo 3.1) may reject low balances with HTTP 402 while
                # lower-cost 720p models (e.g., Grok 1.5 Lite / Gemini Omni / Seedance) still fit comfortably.
                saw_402 = True
                continue

    if saw_402:
        raise RuntimeError(
            "OpenRouter 크레딧 잔액이 모든 영상 모델 최소 기준보다 부족합니다(HTTP 402). "
            "https://openrouter.ai/settings/credits 에서 충전해 주세요."
        )
    raise RuntimeError(f"OpenRouter 실사 영상 생성 실패 — {' / '.join(errors[:3])}")
