"""SQLAlchemy ORM models matching backend/app/db/schema.sql."""

from datetime import date, datetime, timezone
import uuid

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProductRaw(Base):
    """Module 1: Raw sourced candidate products & filter audit trail."""

    __tablename__ = "products_raw"
    __table_args__ = (
        UniqueConstraint("supplier_name", "supplier_product_code", name="uq_raw_supplier_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    supplier_name: Mapped[str] = mapped_column(String(50), nullable=False)
    supplier_product_code: Mapped[str] = mapped_column(String(100), nullable=False)
    raw_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="일반")
    supply_price: Mapped[int] = mapped_column(Integer, nullable=False)
    supply_shipping_fee: Mapped[int] = mapped_column(Integer, nullable=False, default=3000)
    stock_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kc_cert_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    specs: Mapped[dict] = mapped_column(JSON, default=dict)
    trend_keyword: Mapped[str | None] = mapped_column(String(100), nullable=True)
    filter_passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reject_reasons: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Product(Base):
    """PRD Core Table 1: Master product catalog."""

    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    supplier_name: Mapped[str] = mapped_column(String(50), nullable=False)
    supplier_product_code: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(100), default="일반")
    supply_price: Mapped[int] = mapped_column(Integer, nullable=False)
    supply_shipping_fee: Mapped[int] = mapped_column(Integer, nullable=False, default=3000)
    hook_option_price: Mapped[int] = mapped_column(Integer, nullable=False)
    main_option_price: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_margin_rate: Mapped[float] = mapped_column(Float, nullable=False)
    stock_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kc_cert_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    channel_prices: Mapped[dict] = mapped_column(JSON, default=dict)
    specs: Mapped[dict] = mapped_column(JSON, default=dict)
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    orders: Mapped[list["Order"]] = relationship("Order", back_populates="product")
    content: Mapped["ProductContent | None"] = relationship(
        "ProductContent", back_populates="product", uselist=False, cascade="all, delete-orphan"
    )


class Order(Base):
    """PRD Core Table 2: Order & settlement ledger."""

    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    market_name: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    market_order_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    product_id: Mapped[str] = mapped_column(String(36), ForeignKey("products.id"), nullable=False)
    option_type: Mapped[str] = mapped_column(String(20), nullable=False)  # HOOK, MAIN
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sale_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    market_fee: Mapped[int] = mapped_column(Integer, nullable=False)
    net_profit: Mapped[int] = mapped_column(Integer, nullable=False)
    tracking_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    shipping_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    order_status: Mapped[str] = mapped_column(String(30), default="NEW")
    settlement_expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)

    product: Mapped["Product"] = relationship("Product", back_populates="orders")


class ProductContent(Base):
    """Module 3: Generated 5-section HTML, 15s shortform script & card news JSON."""

    __tablename__ = "product_contents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("products.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    detail_html: Mapped[str] = mapped_column(Text, nullable=False)
    shortform_script: Mapped[dict] = mapped_column(JSON, nullable=False)
    card_news: Mapped[list] = mapped_column(JSON, nullable=False)
    seo_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    builder_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    webhook_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    product: Mapped["Product"] = relationship("Product", back_populates="content")


class AdSpend(Base):
    """Module 5: Advertising spend ledger for net profit calculation."""

    __tablename__ = "ad_spends"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    spend_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    market_name: Mapped[str] = mapped_column(String(30), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    memo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AlertLog(Base):
    """Module 4/5/6: Low-stock, reverse-margin, price-change, and urgent CS alerts."""

    __tablename__ = "alert_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    alert_type: Mapped[str] = mapped_column(String(30), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="WARNING")
    product_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    telegram_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class CSTicket(Base):
    """Module 6: Customer Service inquiry & escalation log."""

    __tablename__ = "cs_tickets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    market_name: Mapped[str] = mapped_column(String(30), nullable=False)
    market_order_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    customer_message: Mapped[str] = mapped_column(Text, nullable=False)
    has_attachment: Mapped[bool] = mapped_column(Boolean, default=False)
    attachment_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    delay_days: Mapped[int] = mapped_column(Integer, default=0)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    handling_mode: Mapped[str] = mapped_column(String(20), nullable=False)  # AUTO_REPLIED, ESCALATED
    auto_reply_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    telegram_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="OPEN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SupplierCatalogItem(Base):
    """Persisted B2B supplier product catalog (Onchannel, Dometopia, Domesin, etc.) for automatic sourcing."""

    __tablename__ = "supplier_catalog_items"
    __table_args__ = (
        UniqueConstraint("supplier_name", "supplier_product_code", name="uq_catalog_supplier_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    supplier_name: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    supplier_product_code: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    raw_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="생활/디지털")
    supply_price: Mapped[int] = mapped_column(Integer, nullable=False)
    supply_shipping_fee: Mapped[int] = mapped_column(Integer, nullable=False, default=3000)
    stock_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=150)
    kc_cert_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    detail_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    specs: Mapped[dict] = mapped_column(JSON, default=dict)
    is_oversea: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class ApprovalPublishJob(Base):
    """Sequential FIFO approval pipeline job:
    1. Detail page generation (8-section)
    2. Drama-style shortform video/GIF generation (reflecting real product image/packaging)
    3. Top-of-detail-page shortform embedding
    4. Naver SmartStore live publish (ONLY if both detail page & shortform succeeded)
    """

    __tablename__ = "approval_publish_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True
    )
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    supplier_product_code: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    queue_position: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="QUEUED", index=True
    )  # QUEUED, DETAIL_GENERATING, SHORTFORM_GENERATING, DETAIL_EMBEDDING, PUBLISHING, COMPLETED, FAILED_HOLD
    current_step: Mapped[str] = mapped_column(String(120), nullable=False, default="승인 대기열 등록됨")
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    shortform_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="PENDING"
    )  # PENDING, GENERATING, COMPLETED, FAILED
    shortform_video_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    shortform_gif_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    shortform_cdn_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    shortform_engine: Mapped[str | None] = mapped_column(String(80), nullable=True)
    shortform_drama_scenario: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    naver_origin_product_no: Mapped[str | None] = mapped_column(String(60), nullable=True)
    naver_category_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    naver_category_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    failure_stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
