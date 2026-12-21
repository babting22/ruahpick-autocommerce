"""External Notifications & Webhook Dispatchers (Telegram Bot API + Make/n8n)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import get_settings


@dataclass
class DispatchResult:
    target: str
    mode: str  # LIVE or DRY_RUN
    success: bool
    status_code: int | None
    detail: str
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def send_telegram_alert(
    title: str,
    message: str,
    severity: str = "WARNING",
    bot_token: str | None = None,
    chat_id: str | None = None,
    client: httpx.Client | None = None,
) -> DispatchResult:
    """Send urgent operational alert to Telegram Bot API (or DRY_RUN if unconfigured)."""
    settings = get_settings()
    token = (bot_token if bot_token is not None else settings.telegram_bot_token).strip()
    target_chat = (chat_id if chat_id is not None else settings.telegram_chat_id).strip()
    now_iso = datetime.now(timezone.utc).isoformat()

    icon_map = {
        "CRITICAL": "🚨",
        "WARNING": "⚠️",
        "SUCCESS": "✅",
        "INFO": "📢",
    }
    icon = icon_map.get(severity.upper(), "📢")
    formatted_text = f"{icon} [Ruah Pick 자동화] {title}\n\n{message}"

    if not token or not target_chat:
        return DispatchResult(
            target="TELEGRAM",
            mode="DRY_RUN",
            success=True,
            status_code=None,
            detail=f"DRY_RUN simulated Telegram alert: {formatted_text}",
            timestamp=now_iso,
        )

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": target_chat,
        "text": formatted_text,
        "disable_web_page_preview": True,
    }

    try:
        if client is not None:
            resp = client.post(url, json=payload, timeout=10.0)
        else:
            with httpx.Client(timeout=10.0) as http:
                resp = http.post(url, json=payload)

        ok = 200 <= resp.status_code < 300
        return DispatchResult(
            target="TELEGRAM",
            mode="LIVE",
            success=ok,
            status_code=resp.status_code,
            detail=resp.text[:300],
            timestamp=now_iso,
        )
    except Exception as exc:
        return DispatchResult(
            target="TELEGRAM",
            mode="LIVE",
            success=False,
            status_code=None,
            detail=f"Telegram request error: {exc}",
            timestamp=now_iso,
        )


def dispatch_sns_webhook(
    payload: dict[str, Any],
    webhook_url: str | None = None,
    client: httpx.Client | None = None,
) -> DispatchResult:
    """Dispatch shortform script & card news JSON to Make/n8n scheduling webhook."""
    settings = get_settings()
    url = (webhook_url if webhook_url is not None else settings.sns_webhook_url).strip()
    now_iso = datetime.now(timezone.utc).isoformat()

    if not url:
        return DispatchResult(
            target="SNS_WEBHOOK",
            mode="DRY_RUN",
            success=True,
            status_code=None,
            detail="DRY_RUN simulated Make/n8n webhook dispatch (SNS_WEBHOOK_URL not configured).",
            timestamp=now_iso,
        )

    try:
        if client is not None:
            resp = client.post(url, json=payload, timeout=15.0)
        else:
            with httpx.Client(timeout=15.0) as http:
                resp = http.post(url, json=payload)

        ok = 200 <= resp.status_code < 300
        return DispatchResult(
            target="SNS_WEBHOOK",
            mode="LIVE",
            success=ok,
            status_code=resp.status_code,
            detail=resp.text[:300],
            timestamp=now_iso,
        )
    except Exception as exc:
        return DispatchResult(
            target="SNS_WEBHOOK",
            mode="LIVE",
            success=False,
            status_code=None,
            detail=f"Webhook dispatch error: {exc}",
            timestamp=now_iso,
        )
