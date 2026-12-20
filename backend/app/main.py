"""FastAPI Application Entry Point (Auto-Commerce Studio)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.db.database import init_db
from app.engines.order_inventory_worker import start_scheduler
from app.routers import contents, cs, dashboard, orders, products


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    scheduler = start_scheduler()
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

@app.middleware("http")
async def add_private_network_access_header(request: Request, call_next):
    # Support Chrome/Edge Private Network Access so https://babting22.github.io can call local PC FastAPI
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
    return response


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

app.include_router(dashboard.router)
app.include_router(products.router)
app.include_router(contents.router)
app.include_router(orders.router)
app.include_router(cs.router)


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok", "service": "auto-commerce-studio"}
