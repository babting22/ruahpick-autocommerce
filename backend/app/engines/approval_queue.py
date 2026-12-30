"""Sequential FIFO Approval -> Detail Page -> Drama Shortform -> SmartStore Live Worker.

Strict guarantees:
1. Strictly sequential FIFO execution (single background worker, 1 product at a time).
   Multiple approved products queue in approval order: #1 completes live before #2 starts.
2. Exact 4-step pipeline per product:
   Step 1: 8-section detail page auto-generation (preserving existing builder engine)
   Step 2: Drama-style shortform generation (reflecting real product image/packaging)
   Step 3: Top-of-detail-page shortform embedding
   Step 4: Naver SmartStore live publish (uploading shortform to Naver CDN at top of detailContent)
3. Hard Fail-Safe Gate:
   SmartStore live publish NEVER runs unless drama shortform generation succeeded.
   If shortform fails, job moves to FAILED_HOLD with exact failure reason shown on UI,
   product stays un-published (PENDING), and the queue proceeds to the next waiting item.
4. Permanent Top Shortform Persistence:
   Once uploaded to Naver Shopping CDN (`shop-phinf.pstatic.net`), the permanent CDN URL is
   stored in both SmartStore `detailContent` and `ProductContent.builder_state["top_shortform"]`
   so it remains intact at the top of the detail page even after the product leaves the list.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.models import AlertLog, ApprovalPublishJob, Product, ProductContent
from app.engines.content_generator import generate_and_save_content
from app.engines.detail_builder_8step import render_8section_detail_html
from app.engines.shortform_generator import (
    ShortformGenerationError,
    generate_drama_shortform_for_product,
)

ACTIVE_JOB_STATUSES = (
    "QUEUED",
    "DETAIL_GENERATING",
    "SHORTFORM_GENERATING",
    "DETAIL_EMBEDDING",
    "PUBLISHING",
)
PROCESSING_JOB_STATUSES = (
    "DETAIL_GENERATING",
    "SHORTFORM_GENERATING",
    "DETAIL_EMBEDDING",
    "PUBLISHING",
)

_WORKER_LOCK = threading.Lock()
_QUEUE_WAKE_EVENT = threading.Event()
_WORKER_THREAD: threading.Thread | None = None
_JOB_API_KEYS: dict[str, str] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def serialize_approval_job(
    job: ApprovalPublishJob,
    wait_order: int | None = None,
) -> dict[str, Any]:
    return {
        "id": job.id,
        "product_id": job.product_id,
        "product_name": job.product_name,
        "supplier_name": job.supplier_name,
        "supplier_product_code": job.supplier_product_code,
        "queue_position": job.queue_position,
        "wait_order": wait_order,
        "status": job.status,
        "current_step": job.current_step,
        "progress_pct": job.progress_pct,
        "shortform_status": job.shortform_status,
        "shortform_video_url": job.shortform_video_url,
        "shortform_gif_url": job.shortform_gif_url,
        "shortform_cdn_url": job.shortform_cdn_url,
        "shortform_engine": job.shortform_engine,
        "shortform_drama_scenario": job.shortform_drama_scenario,
        "naver_origin_product_no": job.naver_origin_product_no,
        "naver_category_id": job.naver_category_id,
        "naver_category_name": job.naver_category_name,
        "failure_stage": job.failure_stage,
        "failure_reason": job.failure_reason,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


def _next_queue_position(db: Session) -> int:
    max_pos = db.query(func.max(ApprovalPublishJob.queue_position)).scalar()
    return int(max_pos or 0) + 1


def enqueue_product_approval(
    db: Session,
    product_id: str,
    api_key: str | None = None,
    start_worker: bool = True,
) -> dict[str, Any]:
    """Add an approved product to the sequential FIFO publish queue."""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise ValueError("해당 상품을 찾을 수 없습니다.")

    existing = (
        db.query(ApprovalPublishJob)
        .filter(
            ApprovalPublishJob.product_id == product.id,
            ApprovalPublishJob.status.in_(ACTIVE_JOB_STATUSES),
        )
        .order_by(ApprovalPublishJob.queue_position.asc())
        .first()
    )
    if existing:
        if start_worker:
            ensure_approval_worker_started()
            _QUEUE_WAKE_EVENT.set()
        return {
            "already_queued": True,
            "job": serialize_approval_job(existing),
            "queue": list_approval_queue_snapshot(db),
        }

    job = ApprovalPublishJob(
        product_id=product.id,
        product_name=product.product_name,
        supplier_name=product.supplier_name or "",
        supplier_product_code=product.supplier_product_code or "",
        queue_position=_next_queue_position(db),
        status="QUEUED",
        current_step="승인 대기열 등록됨 (순차 처리 대기)",
        progress_pct=5,
        shortform_status="PENDING",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    if api_key and api_key.strip():
        _JOB_API_KEYS[job.id] = api_key.strip()

    if start_worker:
        ensure_approval_worker_started()
        _QUEUE_WAKE_EVENT.set()

    return {
        "already_queued": False,
        "job": serialize_approval_job(job),
        "queue": list_approval_queue_snapshot(db),
    }


def retry_failed_approval_job(
    db: Session,
    job_id: str,
    api_key: str | None = None,
    start_worker: bool = True,
) -> dict[str, Any]:
    """Re-queue a FAILED_HOLD job at the end of the FIFO queue for retry."""
    job = db.query(ApprovalPublishJob).filter(ApprovalPublishJob.id == job_id).first()
    if not job:
        raise ValueError("해당 승인 작업을 찾을 수 없습니다.")

    job.queue_position = _next_queue_position(db)
    job.status = "QUEUED"
    job.current_step = "재시도 대기열 등록됨"
    job.progress_pct = 5
    job.shortform_status = "PENDING"
    job.failure_stage = None
    job.failure_reason = None
    job.started_at = None
    job.completed_at = None
    db.commit()
    db.refresh(job)

    if api_key and api_key.strip():
        _JOB_API_KEYS[job.id] = api_key.strip()

    if start_worker:
        ensure_approval_worker_started()
        _QUEUE_WAKE_EVENT.set()

    return {
        "retried": True,
        "job": serialize_approval_job(job),
        "queue": list_approval_queue_snapshot(db),
    }


def list_approval_queue_snapshot(db: Session, limit: int = 30) -> dict[str, Any]:
    """Return live sequential approval queue view: currently processing, waiting order, held/failed, completed."""
    processing_row = (
        db.query(ApprovalPublishJob)
        .filter(ApprovalPublishJob.status.in_(PROCESSING_JOB_STATUSES))
        .order_by(ApprovalPublishJob.queue_position.asc())
        .first()
    )
    waiting_rows = (
        db.query(ApprovalPublishJob)
        .filter(ApprovalPublishJob.status == "QUEUED")
        .order_by(ApprovalPublishJob.queue_position.asc())
        .all()
    )
    held_rows = (
        db.query(ApprovalPublishJob)
        .filter(ApprovalPublishJob.status == "FAILED_HOLD")
        .order_by(ApprovalPublishJob.updated_at.desc())
        .limit(limit)
        .all()
    )
    completed_rows = (
        db.query(ApprovalPublishJob)
        .filter(ApprovalPublishJob.status == "COMPLETED")
        .order_by(ApprovalPublishJob.completed_at.desc())
        .limit(limit)
        .all()
    )

    waiting_list = [
        serialize_approval_job(row, wait_order=idx + 1) for idx, row in enumerate(waiting_rows)
    ]
    processing_dict = serialize_approval_job(processing_row, wait_order=0) if processing_row else None
    held_list = [serialize_approval_job(row) for row in held_rows]
    completed_list = [serialize_approval_job(row) for row in completed_rows]

    # Latest job per product_id for fast product-row status rendering
    by_product: dict[str, dict[str, Any]] = {}
    for item in [
        *([processing_dict] if processing_dict else []),
        *waiting_list,
        *held_list,
        *completed_list,
    ]:
        pid = item.get("product_id")
        if pid and pid not in by_product:
            by_product[pid] = item

    return {
        "is_busy": processing_dict is not None or len(waiting_list) > 0,
        "processing": processing_dict,
        "waiting": waiting_list,
        "waiting_count": len(waiting_list),
        "held_failed": held_list,
        "completed": completed_list,
        "by_product_id": by_product,
    }


def _mark_job_failed(
    db: Session,
    job: ApprovalPublishJob,
    stage: str,
    reason: str,
    shortform_failed: bool = False,
) -> ApprovalPublishJob:
    job.status = "FAILED_HOLD"
    job.failure_stage = stage
    job.failure_reason = reason
    if shortform_failed:
        job.shortform_status = "FAILED"
    job.current_step = f"라이브 보류 ({stage} 단계 실패)"
    job.completed_at = _utcnow()
    db.add(
        AlertLog(
            alert_type="APPROVAL_PIPELINE_HOLD",
            severity="WARNING",
            product_id=job.product_id,
            title=f"승인 라이브 보류 ({stage}): {job.product_name}",
            message=reason,
            telegram_sent=False,
        )
    )
    db.commit()
    db.refresh(job)
    return job


def process_single_approval_job(
    db: Session,
    job_id: str,
    api_key: str | None = None,
    naver_client: Any | None = None,
    shortform_generator_fn: Any | None = None,
) -> ApprovalPublishJob:
    """Execute one approval job strictly through Steps 1 -> 2 -> 3 -> 4.

    Never publishes to Naver SmartStore unless Step 2 (drama shortform) succeeds.
    """
    job = db.query(ApprovalPublishJob).filter(ApprovalPublishJob.id == job_id).first()
    if not job:
        raise ValueError(f"Job not found: {job_id}")

    product = db.query(Product).filter(Product.id == job.product_id).first()
    if not product:
        return _mark_job_failed(
            db, job, stage="DETAIL_PAGE", reason="상품이 DB에서 삭제되어 승인 처리를 중단했습니다."
        )

    effective_key = api_key or _JOB_API_KEYS.pop(job.id, None)

    # ── STEP 1: 8-Section Detail Page Generation ────────────────────────────────
    job.status = "DETAIL_GENERATING"
    job.started_at = _utcnow()
    job.current_step = "1/4 · 8섹션 상세페이지 자동 생성 중"
    job.progress_pct = 20
    db.commit()

    try:
        generate_and_save_content(
            db=db,
            product=product,
            dispatch_webhook=False,
            tone="brand",
            api_key=effective_key,
        )
        content = db.query(ProductContent).filter(ProductContent.product_id == product.id).first()
        if not content or not isinstance(content.builder_state, dict):
            raise RuntimeError("8섹션 상세페이지 저장 결과를 확인할 수 없습니다.")
    except Exception as exc:
        return _mark_job_failed(
            db,
            job,
            stage="DETAIL_PAGE",
            reason=f"상세페이지 생성 실패: {exc}",
        )

    # ── STEP 2: Drama-Style Shortform Auto-Generation (STRICT GATE) ─────────────
    job.status = "SHORTFORM_GENERATING"
    job.shortform_status = "GENERATING"
    job.current_step = "2/4 · 실사용 드라마 숏폼 자동 생성 중 (실제 상품·포장 반영)"
    job.progress_pct = 50
    db.commit()

    sf_fn = shortform_generator_fn or generate_drama_shortform_for_product
    try:
        sf_result = sf_fn(product, api_key=effective_key)
        has_gif = bool(sf_result.gif_local_path and Path(sf_result.gif_local_path).exists())
        has_vid = bool(sf_result.video_local_path and Path(sf_result.video_local_path).exists())
        if not has_gif and not has_vid:
            raise ShortformGenerationError("생성된 숏폼 미디어 파일(GIF/MP4)을 확인할 수 없어 라이브를 보류합니다.")
    except Exception as exc:
        # STRICT RULE: Never publish to SmartStore if shortform failed!
        return _mark_job_failed(
            db,
            job,
            stage="SHORTFORM",
            reason=str(exc),
            shortform_failed=True,
        )

    job.shortform_status = "COMPLETED"
    job.shortform_video_url = sf_result.video_url or None
    job.shortform_gif_url = sf_result.gif_url or None
    job.shortform_engine = sf_result.engine or None
    job.shortform_drama_scenario = {
        "drama_title": sf_result.drama_title,
        "curiosity_line": sf_result.curiosity_line,
        "hook_0_3s": sf_result.hook_0_3s,
        "body_3_12s": sf_result.body_3_12s,
        "cta_12_15s": sf_result.cta_12_15s,
        "scenes": sf_result.scenes,
    }
    db.commit()

    # ── STEP 3: Embed Drama Shortform at Top of Detail Page ─────────────────────
    job.status = "DETAIL_EMBEDDING"
    job.current_step = "3/4 · 상세페이지 상단 드라마 숏폼 결합 중"
    job.progress_pct = 75
    db.commit()

    try:
        top_shortform_meta: dict[str, Any] = {
            "status": "COMPLETED",
            "failure_reason": None,
            "drama_title": sf_result.drama_title,
            "curiosity_line": sf_result.curiosity_line,
            "scenario_summary": getattr(sf_result, "scenario_summary", ""),
            "gif_url": sf_result.gif_url,
            "gif_local_path": sf_result.gif_local_path,
            "video_url": sf_result.video_url,
            "video_local_path": sf_result.video_local_path,
            "first_frame_url": getattr(sf_result, "first_frame_url", ""),
            "engine": sf_result.engine,
            "duration_seconds": sf_result.duration_seconds,
            "scenes": sf_result.scenes,
            "cdn_url": "",
        }
        updated_state = dict(content.builder_state or {})
        updated_state["top_shortform"] = top_shortform_meta

        updated_script = dict(content.shortform_script or {})
        updated_script.update(
            {
                "duration_seconds": sf_result.duration_seconds,
                "drama_title": sf_result.drama_title,
                "curiosity_line": sf_result.curiosity_line,
                "hook_0_3s": sf_result.hook_0_3s,
                "body_3_12s": sf_result.body_3_12s,
                "cta_12_15s": sf_result.cta_12_15s,
                "scenes": sf_result.scenes,
                "gif_url": sf_result.gif_url,
                "video_url": sf_result.video_url,
                "engine": sf_result.engine,
            }
        )
        content.builder_state = updated_state
        content.shortform_script = updated_script
        content.detail_html = render_8section_detail_html(product, updated_state)
        db.commit()
        db.refresh(content)
    except Exception as exc:
        return _mark_job_failed(
            db,
            job,
            stage="DETAIL_EMBEDDING",
            reason=f"상세페이지 상단 숏폼 결합 실패: {exc}",
        )

    # ── STEP 4: Naver SmartStore Live Publish (ONLY after shortform COMPLETED) ──
    if job.shortform_status != "COMPLETED":
        return _mark_job_failed(
            db,
            job,
            stage="SHORTFORM",
            reason="숏폼 생성 완료 상태가 확인되지 않아 스마트스토어 라이브를 차단했습니다.",
            shortform_failed=True,
        )

    job.status = "PUBLISHING"
    job.current_step = "4/4 · 네이버 스마트스토어 상단 숏폼 업로드 및 라이브 등록 중"
    job.progress_pct = 88
    db.commit()

    try:
        from app.adapters.naver_commerce import NaverCommerceClient

        client = naver_client or NaverCommerceClient()
        if not client.is_configured():
            raise RuntimeError(
                "네이버 커머스 API 키(NAVER_CLIENT_ID / NAVER_CLIENT_SECRET)가 설정되어 있지 않습니다."
            )

        existing_origin_no = (product.specs or {}).get("스마트스토어원상품번호")
        pub_res = client.publish_product(
            product=product,
            content=content,
            display_status="ON",
            existing_origin_product_no=existing_origin_no,
            render_mode="full_image",
        )

        # Persist permanent Naver CDN URL for top shortform so it survives even if product leaves list
        cdn_sf_url = str(pub_res.get("shortform_cdn_url") or "").strip()
        if cdn_sf_url:
            st = dict(content.builder_state or {})
            tsf = dict(st.get("top_shortform") or {})
            tsf["cdn_url"] = cdn_sf_url
            st["top_shortform"] = tsf
            content.builder_state = st
            content.detail_html = render_8section_detail_html(product, st)
            job.shortform_cdn_url = cdn_sf_url

        specs = dict(product.specs or {})
        if pub_res.get("origin_product_no"):
            specs["스마트스토어원상품번호"] = pub_res["origin_product_no"]
        if pub_res.get("smartstore_channel_product_no"):
            specs["스마트스토어상품번호"] = pub_res["smartstore_channel_product_no"]
        if cdn_sf_url:
            specs["상단숏폼CDN"] = cdn_sf_url
        product.specs = specs
        product.status = "ACTIVE"

        job.naver_origin_product_no = (
            str(pub_res["origin_product_no"]) if pub_res.get("origin_product_no") else None
        )
        job.naver_category_id = str(pub_res.get("leaf_category_id") or "") or None
        job.naver_category_name = str(pub_res.get("category_name") or "") or None
        job.status = "COMPLETED"
        job.current_step = "완료 · 상세페이지 + 상단 드라마 숏폼 스마트스토어 라이브 완료"
        job.progress_pct = 100
        job.completed_at = _utcnow()
        db.commit()
        db.refresh(job)

        # Telegram notification (non-fatal)
        try:
            from app.adapters.notifications import send_telegram_alert

            send_telegram_alert(
                title=f"승인 원스톱 라이브 완료: {product.product_name[:28]}",
                message=(
                    f"🎬 드라마 숏폼: {sf_result.drama_title}\n"
                    f"🏷️ 카테고리: {job.naver_category_name or '-'}\n"
                    f"💰 단품 무료배송가: {int(pub_res.get('sale_price') or 0):,}원\n"
                    f"🆔 스마트스토어 원상품번호: #{job.naver_origin_product_no or '-'}\n"
                    f"🔗 관리자: {pub_res.get('seller_center_url') or '-'}"
                ),
                severity="SUCCESS",
            )
        except Exception:
            pass

        return job
    except Exception as exc:
        return _mark_job_failed(
            db,
            job,
            stage="PUBLISH",
            reason=f"스마트스토어 라이브 등록 실패: {exc}",
        )


def run_next_queued_job_once(
    db: Session,
    naver_client: Any | None = None,
    shortform_generator_fn: Any | None = None,
) -> ApprovalPublishJob | None:
    """Pop and execute the oldest QUEUED job in strict FIFO order (used by worker & unit tests)."""
    next_job = (
        db.query(ApprovalPublishJob)
        .filter(ApprovalPublishJob.status == "QUEUED")
        .order_by(ApprovalPublishJob.queue_position.asc())
        .first()
    )
    if not next_job:
        return None
    return process_single_approval_job(
        db=db,
        job_id=next_job.id,
        naver_client=naver_client,
        shortform_generator_fn=shortform_generator_fn,
    )


def _worker_loop() -> None:
    """Single-threaded daemon loop guaranteeing strict sequential 1-by-1 execution."""
    while True:
        _QUEUE_WAKE_EVENT.wait(timeout=5.0)
        _QUEUE_WAKE_EVENT.clear()

        while True:
            try:
                with SessionLocal() as db:
                    next_job = (
                        db.query(ApprovalPublishJob)
                        .filter(ApprovalPublishJob.status == "QUEUED")
                        .order_by(ApprovalPublishJob.queue_position.asc())
                        .first()
                    )
                    if not next_job:
                        break
                    process_single_approval_job(db=db, job_id=next_job.id)
            except Exception as e:
                print(f"[approval_queue] worker loop error: {e}")
                break


def recover_interrupted_jobs_and_start_worker() -> None:
    """On server startup, recover any interrupted in-progress jobs back to QUEUED and start FIFO worker."""
    try:
        with SessionLocal() as db:
            interrupted = (
                db.query(ApprovalPublishJob)
                .filter(ApprovalPublishJob.status.in_(PROCESSING_JOB_STATUSES))
                .all()
            )
            for job in interrupted:
                job.status = "QUEUED"
                job.current_step = "서버 재시작 후 순차 재개 대기 중"
                job.progress_pct = 5
            if interrupted:
                db.commit()
    except Exception as e:
        print(f"[approval_queue] startup recovery note: {e}")
    ensure_approval_worker_started()
    _QUEUE_WAKE_EVENT.set()


def ensure_approval_worker_started() -> None:
    global _WORKER_THREAD
    with _WORKER_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        _WORKER_THREAD = threading.Thread(
            target=_worker_loop,
            name="approval-fifo-worker",
            daemon=True,
        )
        _WORKER_THREAD.start()
