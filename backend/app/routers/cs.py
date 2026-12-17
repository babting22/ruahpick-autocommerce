"""Customer Service (AI CS Agent & Escalation) API Router."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import CSTicket
from app.engines.cs_agent import process_and_record_inquiry

router = APIRouter(prefix="/api/cs", tags=["cs"])


class CSInquiryRequest(BaseModel):
    market_name: str = Field(default="NAVER")
    market_order_id: str | None = None
    customer_message: str
    has_attachment: bool = False
    attachment_description: str | None = None
    delay_days: int = 0


@router.get("/tickets")
def list_tickets(db: Session = Depends(get_db)) -> list[dict]:
    tickets = db.query(CSTicket).order_by(CSTicket.created_at.desc()).all()
    return [
        {
            "id": t.id,
            "market_name": t.market_name,
            "market_order_id": t.market_order_id,
            "customer_message": t.customer_message,
            "has_attachment": t.has_attachment,
            "delay_days": t.delay_days,
            "category": t.category,
            "handling_mode": t.handling_mode,
            "auto_reply_text": t.auto_reply_text,
            "escalation_reason": t.escalation_reason,
            "telegram_notified": t.telegram_notified,
            "status": t.status,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tickets
    ]


@router.post("/inquiries")
def submit_inquiry(req: CSInquiryRequest, db: Session = Depends(get_db)) -> dict:
    return process_and_record_inquiry(
        db=db,
        market_name=req.market_name,
        customer_message=req.customer_message,
        market_order_id=req.market_order_id,
        has_attachment=req.has_attachment,
        attachment_description=req.attachment_description,
        delay_days=req.delay_days,
    )
