"""Application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = BASE_DIR.parent


class Settings(BaseSettings):
    """Central configuration for Auto-Commerce Studio."""

    model_config = SettingsConfigDict(
        env_file=str(WORKSPACE_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    tax_type: Literal["GENERAL", "SIMPLIFIED"] = "GENERAL"

    # Database: local SQLite default; switch to Supabase PostgreSQL via DATABASE_URL
    database_url: str = f"sqlite:///{(WORKSPACE_ROOT / 'auto_commerce.db').as_posix()}"
    supabase_url: str = ""
    supabase_service_role_key: str = ""

    # AI Providers: OpenRouter unified token (sk-or-v1-...) or direct Gemini API (AIza...)
    openrouter_api_key: str = ""
    openrouter_text_model: str = "google/gemini-2.5-flash"
    openrouter_image_model: str = "google/gemini-2.5-flash-image"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"

    # External Workflow & Alerts
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    sns_webhook_url: str = ""

    # Supplier APIs
    domaemae_api_key: str = ""
    onchannel_api_key: str = ""
    ownerclan_api_key: str = ""
    ownerclan_username: str = ""
    ownerclan_password: str = ""

    # Market APIs (SmartStore / Coupang Wing & optional Coupang Partners / Naver Shopping Open API)
    naver_client_id: str = ""
    naver_client_secret: str = ""
    naver_openapi_client_id: str = ""
    naver_openapi_client_secret: str = ""
    coupang_access_key: str = ""
    coupang_secret_key: str = ""
    coupang_vendor_id: str = ""
    coupang_partners_access_key: str = ""
    coupang_partners_secret_key: str = ""

    # Pricing & Fail-Safe Thresholds
    default_target_margin_rate: float = 10.0
    reverse_margin_lock_threshold: float = 5.0
    min_sourcing_stock_qty: int = 50
    low_stock_out_of_stock_threshold: int = 5
    max_market_seller_count: int = 10  # 블루오션 검증: 동일 상품 판매처 10곳 미만
    naver_fee_rate: float = 0.058
    coupang_fee_rate: float = 0.108


@lru_cache
def get_settings() -> Settings:
    return Settings()
