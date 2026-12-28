"""Products, Sourcing, and Dynamic Pricing API Router."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AlertLog, Product
from app.engines.pricing_engine import (
    MarketChannel,
    TaxType,
    build_multi_channel_pricing,
    evaluate_reverse_margin_lock,
)
from app.engines.order_inventory_worker import (
    get_active_scheduler,
    run_midnight_auto_sourcing_cycle,
)
from app.engines.sourcing_engine import (
    load_sourcing_schedule_state,
    run_sourcing_pipeline,
    select_criteria_matching_keywords,
)

router = APIRouter(prefix="/api/products", tags=["products"])


class SourcingRequest(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    tax_type: Literal["GENERAL", "SIMPLIFIED"] = "GENERAL"
    auto_select_keywords: bool = False


class PricingSimulateRequest(BaseModel):
    supply_price: int = Field(..., gt=0)
    supply_shipping_fee: int = Field(default=3000, ge=0)
    target_margin_rate: float = Field(default=25.0, gt=0, lt=75)
    tax_type: Literal["GENERAL", "SIMPLIFIED"] = "GENERAL"
    current_hook_price: int | None = None


class ProductStatusUpdate(BaseModel):
    status: Literal["PENDING", "ACTIVE", "OUT_OF_STOCK", "HALTED"]


class CostUpdateRequest(BaseModel):
    new_supply_price: int = Field(..., gt=0)
    new_supply_shipping_fee: int = Field(default=3000, ge=0)
    auto_apply: bool = True


class CatalogUploadRequest(BaseModel):
    supplier_name: str = Field(..., min_length=1, max_length=50)
    filename: str = Field(..., min_length=1, max_length=255)
    content_base64: str = Field(..., min_length=4)


class ApprovePublishRequest(BaseModel):
    api_key: str | None = None


def _serialize_product(p: Product) -> dict:
    return {
        "id": p.id,
        "supplier_name": p.supplier_name,
        "supplier_product_code": p.supplier_product_code,
        "product_name": p.product_name,
        "category": p.category,
        "supply_price": p.supply_price,
        "supply_shipping_fee": p.supply_shipping_fee,
        "hook_option_price": p.hook_option_price,
        "main_option_price": p.main_option_price,
        "expected_margin_rate": p.expected_margin_rate,
        "stock_qty": p.stock_qty,
        "kc_cert_number": p.kc_cert_number,
        "channel_prices": p.channel_prices or {},
        "specs": p.specs or {},
        "image_urls": p.image_urls or [],
        "status": p.status,
        "has_content": p.content is not None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


@router.get("")
def list_products(
    status: str | None = None,
    include_expired: bool = False,
    today_only: bool = True,
    db: Session = Depends(get_db),
) -> list[dict]:
    """List products with automatic KST midnight expiration filtering.

    - By default, EXPIRED items are hidden.
    - PENDING (unreviewed) items sourced before today's KST midnight are automatically filtered out
      so the dashboard only presents fresh items sourced for today.
    """
    from datetime import datetime, timezone, timedelta
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    kst_today_midnight = kst_now.replace(hour=0, minute=0, second=0, microsecond=0)
    utc_today_midnight = kst_today_midnight - timedelta(hours=9)

    query = db.query(Product)
    if status:
        query = query.filter(Product.status == status)
    elif not include_expired:
        query = query.filter(Product.status != "EXPIRED")

    # If today_only is True, unapproved PENDING items from previous days are hidden
    if today_only and (not status or status == "PENDING"):
        query = query.filter(
            ~((Product.status == "PENDING") & (Product.created_at < utc_today_midnight))
        )

    items = query.order_by(Product.updated_at.desc()).all()
    return [_serialize_product(p) for p in items]


@router.post("/midnight-expire")
def trigger_midnight_expire(db: Session = Depends(get_db)) -> dict:
    """Manually run midnight expiration for unapproved PENDING products."""
    from app.engines.order_inventory_worker import expire_unapproved_midnight_products
    return expire_unapproved_midnight_products(db)


@router.get("/sourcing/schedule-status")
def get_sourcing_schedule_status() -> dict:
    """Return KST 00:00 auto-sourcing schedule status & criteria-matched keywords."""
    state = load_sourcing_schedule_state()
    scheduler = get_active_scheduler()
    if scheduler and scheduler.running:
        job = scheduler.get_job("job_midnight_auto_sourcing")
        if job and job.next_run_time:
            state["schedule_active"] = True
            state["next_run_kst"] = job.next_run_time.strftime("%Y-%m-%d %H:%M:%S KST")
    else:
        state["schedule_active"] = False
    return state


@router.post("/sourcing/run")
def trigger_sourcing(req: SourcingRequest, db: Session = Depends(get_db)) -> dict:
    cleaned = [k.strip() for k in (req.keywords or []) if k and k.strip()]
    use_auto = req.auto_select_keywords or not cleaned
    target_keywords = select_criteria_matching_keywords() if use_auto else cleaned
    return run_sourcing_pipeline(
        db,
        keywords=target_keywords,
        tax_type=TaxType(req.tax_type),
        record_schedule_state=True,
        trigger_type="MANUAL_AUTO_CRITERIA" if use_auto else "MANUAL_CUSTOM",
    )


@router.post("/sourcing/run-midnight-now")
def trigger_midnight_sourcing_now(db: Session = Depends(get_db)) -> dict:
    """Immediately run the KST 00:00 cycle (expire yesterday's PENDING + criteria-keyword sourcing)."""
    return run_midnight_auto_sourcing_cycle(db, trigger_type="MANUAL_MIDNIGHT_CYCLE")


@router.post("/pricing/simulate")
def simulate_pricing(req: PricingSimulateRequest) -> dict:
    plans = build_multi_channel_pricing(
        supply_price=req.supply_price,
        supply_shipping_fee=req.supply_shipping_fee,
        target_margin_rate=req.target_margin_rate,
        tax_type=TaxType(req.tax_type),
    )
    response: dict = {
        "channels": {k: v.to_dict() for k, v in plans.items()},
        "reverse_margin_check": None,
    }
    if req.current_hook_price is not None and req.current_hook_price > 0:
        response["reverse_margin_check"] = {
            "NAVER": evaluate_reverse_margin_lock(
                current_hook_price=req.current_hook_price,
                new_supply_price=req.supply_price,
                new_supply_shipping_fee=req.supply_shipping_fee,
                channel=MarketChannel.NAVER,
                tax_type=TaxType(req.tax_type),
            ).to_dict(),
            "COUPANG": evaluate_reverse_margin_lock(
                current_hook_price=req.current_hook_price,
                new_supply_price=req.supply_price,
                new_supply_shipping_fee=req.supply_shipping_fee,
                channel=MarketChannel.COUPANG,
                tax_type=TaxType(req.tax_type),
            ).to_dict(),
        }
    return response


@router.patch("/{product_id}/status")
def update_product_status(
    product_id: str, body: ProductStatusUpdate, db: Session = Depends(get_db)
) -> dict:
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    product.status = body.status
    db.commit()
    db.refresh(product)
    return _serialize_product(product)


@router.post("/{product_id}/reprice")
def reprice_on_cost_change(
    product_id: str, body: CostUpdateRequest, db: Session = Depends(get_db)
) -> dict:
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    lock = evaluate_reverse_margin_lock(
        current_hook_price=product.hook_option_price,
        new_supply_price=body.new_supply_price,
        new_supply_shipping_fee=body.new_supply_shipping_fee,
        channel=MarketChannel.NAVER,
    )
    plans = build_multi_channel_pricing(
        supply_price=body.new_supply_price,
        supply_shipping_fee=body.new_supply_shipping_fee,
    )

    product.supply_price = body.new_supply_price
    product.supply_shipping_fee = body.new_supply_shipping_fee
    product.channel_prices = {k: v.to_dict() for k, v in plans.items()}

    if lock.is_locked and body.auto_apply:
        if lock.recommended_action == "AUTO_REPRICE":
            product.hook_option_price = lock.recommended_hook_price
            product.main_option_price = lock.recommended_main_price
            product.expected_margin_rate = plans["NAVER"].hook_option.net_margin_rate
        else:
            product.status = "HALTED"
            product.expected_margin_rate = lock.current_margin_rate

        from app.adapters.notifications import send_telegram_alert

        alert_title = f"역마진 방어 락 발동: {product.product_name}"
        alert_msg = lock.warning_message or "순마진율 5% 미만 감지"
        tg = send_telegram_alert(title=alert_title, message=alert_msg, severity="CRITICAL")

        db.add(
            AlertLog(
                alert_type="REVERSE_MARGIN",
                severity="CRITICAL",
                product_id=product.id,
                title=alert_title,
                message=alert_msg,
                telegram_sent=tg.success,
            )
        )
    else:
        product.expected_margin_rate = lock.current_margin_rate

    db.commit()
    db.refresh(product)
    return {"product": _serialize_product(product), "lock_result": lock.to_dict()}


@router.delete("/{product_id}")
def delete_product(product_id: str, db: Session = Depends(get_db)) -> dict:
    """Delete a product from the master list (archives as EXPIRED if referenced by orders)."""
    from app.db.models import Order, ProductContent

    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    has_orders = db.query(Order).filter(Order.product_id == product.id).first() is not None
    if has_orders:
        product.status = "EXPIRED"
        db.commit()
        return {"deleted": False, "archived": True, "product_id": product_id}

    db.query(AlertLog).filter(AlertLog.product_id == product.id).update(
        {AlertLog.product_id: None}, synchronize_session=False
    )
    db.query(ProductContent).filter(ProductContent.product_id == product.id).delete(
        synchronize_session=False
    )
    db.delete(product)
    db.commit()
    return {"deleted": True, "archived": False, "product_id": product_id}


@router.post("/cleanup-non-active")
def cleanup_non_active_products(db: Session = Depends(get_db)) -> dict:
    """Delete all non-ACTIVE products (keeping only currently selling items)."""
    from app.engines.order_inventory_worker import expire_unapproved_midnight_products

    return expire_unapproved_midnight_products(db)


@router.get("/approval-queue")
def get_approval_queue(db: Session = Depends(get_db)) -> dict:
    """Return live sequential FIFO approval queue: currently processing item, waiting order, held failures, completed."""
    from app.engines.approval_queue import list_approval_queue_snapshot

    return list_approval_queue_snapshot(db)


@router.post("/{product_id}/approve-and-publish")
def approve_and_enqueue_publish(
    product_id: str,
    body: ApprovePublishRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """Enqueue approved product for sequential pipeline:
    1. 8-section detail page -> 2. Drama shortform -> 3. Top shortform embed -> 4. SmartStore live.
    """
    from app.engines.approval_queue import enqueue_product_approval

    try:
        return enqueue_product_approval(
            db=db,
            product_id=product_id,
            api_key=(body.api_key if body else None),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/approval-queue/{job_id}/retry")
def retry_approval_queue_job(
    job_id: str,
    body: ApprovePublishRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """Re-queue a FAILED_HOLD approval job at the end of the sequential FIFO queue."""
    from app.engines.approval_queue import retry_failed_approval_job

    try:
        return retry_failed_approval_job(
            db=db,
            job_id=job_id,
            api_key=(body.api_key if body else None),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete("/approval-queue/{job_id}")
def dismiss_approval_queue_job(job_id: str, db: Session = Depends(get_db)) -> dict:
    """Remove a completed or failed-hold record from the queue panel."""
    from app.db.models import ApprovalPublishJob
    from app.engines.approval_queue import PROCESSING_JOB_STATUSES

    job = db.query(ApprovalPublishJob).filter(ApprovalPublishJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status in PROCESSING_JOB_STATUSES:
        raise HTTPException(status_code=400, detail="현재 처리 중인 작업은 삭제할 수 없습니다.")
    db.delete(job)
    db.commit()
    return {"deleted": True, "job_id": job_id}


@router.get("/catalog/summary")
def list_supplier_catalog_summary(db: Session = Depends(get_db)) -> dict:
    """List uploaded external B2B supplier catalogs (Onchannel, Dometopia, etc.) active in auto-sourcing."""
    from app.adapters.catalog_supplier import get_catalog_summary

    items = get_catalog_summary(db)
    return {
        "catalogs": items,
        "total_items": sum(i["item_count"] for i in items),
    }


@router.post("/catalog/upload")
def upload_supplier_catalog(req: CatalogUploadRequest, db: Session = Depends(get_db)) -> dict:
    """Upload a supplier Excel/CSV catalog (.xlsx/.csv) into DB for automatic daily sourcing."""
    from app.adapters.catalog_supplier import decode_base64_file, import_supplier_catalog_file

    try:
        raw_bytes = decode_base64_file(req.content_base64)
        return import_supplier_catalog_file(
            db=db,
            supplier_name=req.supplier_name,
            filename=req.filename,
            raw_bytes=raw_bytes,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/catalog/{supplier_name}")
def clear_supplier_catalog(supplier_name: str, db: Session = Depends(get_db)) -> dict:
    """Delete all catalog rows for a given supplier."""
    from app.db.models import SupplierCatalogItem

    deleted = (
        db.query(SupplierCatalogItem)
        .filter(SupplierCatalogItem.supplier_name == supplier_name)
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"supplier_name": supplier_name, "deleted_count": int(deleted)}
