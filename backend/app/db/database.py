"""Dual-mode database connection (Local SQLite default / Supabase PostgreSQL)."""

from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Base ORM declarative model."""


def _build_engine():
    settings = get_settings()
    url = (settings.database_url or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False}, future=True)
    return create_engine(url, pool_pre_ping=True, future=True)


engine = _build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)


def _seed_active_products_from_snapshot_if_empty() -> None:
    """In production cloud deployments with a fresh empty DB, restore ACTIVE products & detail pages from snapshot.json."""
    import json
    from app.config import WORKSPACE_ROOT
    from app.db.models import Product, ProductContent

    settings = get_settings()
    if settings.app_env != "production":
        return

    snap_path = WORKSPACE_ROOT / "frontend" / "public" / "snapshot.json"
    if not snap_path.exists():
        return

    db = SessionLocal()
    try:
        if db.query(Product).count() > 0:
            return
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        contents_map = snap.get("contents") or {}

        def _to_generated_paths(obj):
            if isinstance(obj, str):
                return obj.replace("/pages-media/", "/generated/")
            if isinstance(obj, list):
                return [_to_generated_paths(x) for x in obj]
            if isinstance(obj, dict):
                return {k: _to_generated_paths(v) for k, v in obj.items()}
            return obj

        restored = 0
        for item in snap.get("products") or []:
            if item.get("status") != "ACTIVE":
                continue
            prod = Product(
                id=item["id"],
                supplier_name=item.get("supplier_name") or "도매매",
                supplier_product_code=item.get("supplier_product_code") or "",
                product_name=item.get("product_name") or "",
                category=item.get("category") or "생활/디지털",
                supply_price=int(item.get("supply_price") or 0),
                supply_shipping_fee=int(item.get("supply_shipping_fee") or 0),
                hook_option_price=int(item.get("hook_option_price") or 0),
                main_option_price=int(item.get("main_option_price") or 0),
                expected_margin_rate=float(item.get("expected_margin_rate") or 10.0),
                stock_qty=int(item.get("stock_qty") or 100),
                kc_cert_number=item.get("kc_cert_number"),
                channel_prices=item.get("channel_prices") or {},
                specs=item.get("specs") or {},
                image_urls=_to_generated_paths(item.get("image_urls") or []),
                status="ACTIVE",
            )
            db.add(prod)
            c_data = contents_map.get(item["id"])
            if isinstance(c_data, dict):
                content = ProductContent(
                    product_id=item["id"],
                    seo_title=c_data.get("seo_title") or prod.product_name,
                    detail_html=_to_generated_paths(c_data.get("detail_html") or ""),
                    builder_state=_to_generated_paths(c_data.get("builder_state") or {}),
                    shortform_script=c_data.get("shortform_script") or {},
                    card_news=c_data.get("card_news") or [],
                )
                db.add(content)
            restored += 1
        if restored:
            db.commit()
            print(f"Restored {restored} ACTIVE products from snapshot.json into cloud DB.")
    except Exception as e:
        db.rollback()
        print(f"Snapshot seed skipped: {e}")
    finally:
        db.close()


def init_db() -> None:
    """Create all tables if they do not exist and apply safe SQLite column migrations."""
    from app.db import models  # noqa: F401

    Base.metadata.create_all(bind=engine)

    # Lightweight auto-migration for newly added nullable columns in existing SQLite DBs
    insp = inspect(engine)
    if insp.has_table("product_contents"):
        cols = {c["name"] for c in insp.get_columns("product_contents")}
        if "builder_state" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE product_contents ADD COLUMN builder_state JSON"))

    _seed_active_products_from_snapshot_if_empty()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
