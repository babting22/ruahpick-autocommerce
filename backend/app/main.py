"""FastAPI Application Entry Point (Auto-Commerce Studio)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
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
