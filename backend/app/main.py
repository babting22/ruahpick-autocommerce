"""FastAPI Application Entry Point (Auto-Commerce Studio)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

from app.config import WORKSPACE_ROOT
from app.db.database import init_db
from app.engines.order_inventory_worker import start_scheduler
from app.routers import contents, cs, dashboard, orders, products


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    scheduler = start_scheduler()
    from app.engines.approval_queue import recover_interrupted_jobs_and_start_worker

    recover_interrupted_jobs_and_start_worker()
    try:
        yield
    finally:
        if scheduler and scheduler.running:
            scheduler.shutdown(wait=False)


app = FastAPI(
    title="Auto-Commerce Studio API",
    description="위탁판매 E2E 무인 자동화 통합 파이프라인 백엔드 API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://babting22.github.io",
    ],
    allow_origin_regex=r"https://.*\.(github\.io|trycloudflare\.com|vercel\.app)",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_private_network_access_header(request: Request, call_next):
    # Registered AFTER CORSMiddleware so it runs OUTERMOST and intercepts Chrome PNA preflight first!
    if request.method == "OPTIONS" and request.headers.get("access-control-request-private-network") == "true":
        origin = request.headers.get("origin", "*")
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Methods": "*",
            "Access-Control-Allow-Headers": request.headers.get("access-control-request-headers", "*"),
            "Access-Control-Allow-Private-Network": "true",
        }
        return Response(status_code=204, headers=headers)
    response = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    if request.url.path.startswith(("/generated/", "/products/")):
        response.headers.setdefault("Access-Control-Allow-Origin", "*")
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response

_GENERATED_DIR = WORKSPACE_ROOT / "frontend" / "public" / "generated"
_GENERATED_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/generated", StaticFiles(directory=str(_GENERATED_DIR)), name="generated")

_PRODUCTS_DIR = WORKSPACE_ROOT / "frontend" / "public" / "products"
if _PRODUCTS_DIR.exists():
    app.mount("/products", StaticFiles(directory=str(_PRODUCTS_DIR)), name="products")

app.include_router(dashboard.router)
app.include_router(products.router)
app.include_router(contents.router)
app.include_router(orders.router)
app.include_router(cs.router)


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok", "service": "auto-commerce-studio"}


@app.get("/api/system/outbound-ip")
def get_outbound_ip() -> dict:
    """Return this backend server's public outbound IP (for Naver Commerce API IP whitelisting)."""
    import urllib.request

    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=6) as resp:
            ip = resp.read().decode("utf-8").strip()
        return {"ok": True, "outbound_ip": ip}
    except Exception as e:
        return {"ok": False, "outbound_ip": None, "error": str(e)}
