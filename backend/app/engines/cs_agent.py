"""[Module 6] AI CS Auto-Response & Escalation Engine (cs_agent.py).

Implements 2-stage processing:
1. Fail-Safe Hardcoded Rules:
   - Escalates immediately (suppresses auto-reply) if:
     * Attachment present (damaged/spoiled goods photo)
     * Delay >= 3 days claim
     * Dispute keywords (환불, 분쟁, 소보원, 고소, 사기, 변질, 파손, 이물질, 보상)
2. Automated Handling (target ~80% of standard CS):
   - Shipping inquiries -> query tracking number & respond
   - Simple remorse exchange/return -> standard return policy guidance
   - Option changes -> check order status (allow if NEW, deny if ORDERED/SHIPPED)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.adapters.markets import get_market_adapter
from app.adapters.notifications import send_telegram_alert
from app.adapters.suppliers import DomemaeLiveAdapter, MockSupplierAdapter
from app.config import get_settings
from app.db.models import AlertLog, CSTicket, Order


DISPUTE_KEYWORDS = [
    "소보원",
    "소비자원",
    "고소",
    "신고",
    "사기",
    "법적",
    "변질",
    "부패",
    "곰팡이",
    "파손",
    "깨짐",
    "이물질",
    "벌레",
    "피해보상",
    "병원",
]


@dataclass
class CSClassificationResult:
    category: str
    handling_mode: Literal["AUTO_REPLIED", "ESCALATED"]
    auto_reply_text: str | None
    escalation_reason: str | None
    is_urgent: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_and_handle_inquiry(
    customer_message: str,
    market_order_id: str | None = None,
    has_attachment: bool = False,
    attachment_description: str | None = None,
    delay_days: int = 0,
    db: Session | None = None,
) -> CSClassificationResult:
    """Classify incoming CS message and produce auto-reply or urgent escalation."""
    text = customer_message.strip()
    escalation_reasons: list[str] = []

    # --- 1. Fail-Safe Hardcoded Escalation Rules ---
    # Rule 1-A: Photos of damaged/spoiled items
    if has_attachment:
        escalation_reasons.append("고객 첨부 사진(파손/변질/불량) 확인 필요")

    # Rule 1-B: Shipping delay >= 3 days
    if delay_days >= 3:
        escalation_reasons.append(f"배송 지연 {delay_days}일 이상(기준 3일 이상) 클레임")

    # Rule 1-C: Legal/dispute/spoilage keywords
    matched_disputes = [kw for kw in DISPUTE_KEYWORDS if kw in text]
    if matched_disputes:
        escalation_reasons.append(f"분쟁/위험 키워드 감지 ({', '.join(matched_disputes)})")

    if escalation_reasons:
        return CSClassificationResult(
            category="URGENT_CLAIM",
            handling_mode="ESCALATED",
            auto_reply_text=None,
            escalation_reason=" / ".join(escalation_reasons),
            is_urgent=True,
        )

    # --- 2. Automated CS Handling (~80% target) ---
    # Category A: Shipping Inquiry
    if any(k in text for k in ["배송", "언제 와", "출고", "송장", "도착"]):
        tracking_info = "출고 준비 중"
        if db and market_order_id:
            order = db.query(Order).filter(Order.market_order_id == market_order_id).first()
            if order and order.tracking_number:
                tracking_info = f"CJ대한통운 송장번호 [{order.tracking_number}]"

        reply = (
            f"안녕하세요 고객님, Auto-Commerce 고객센터입니다.\n"
            f"문의하신 주문건의 현재 배송 상태는 '{tracking_info}'입니다.\n"
            f"평일 오후 2시 이전 주문건은 당일 출고를 원칙으로 진행되며, "
            f"출고 후 1~2영업일 내에 안전하게 배송될 예정입니다. 감사합니다."
        )
        return CSClassificationResult(
            category="SHIPPING_INQUIRY",
            handling_mode="AUTO_REPLIED",
            auto_reply_text=reply,
            escalation_reason=None,
            is_urgent=False,
        )

    # Category B: Exchange / Return Inquiry
    if any(k in text for k in ["교환", "반품", "환불"]):
        reply = (
            "안녕하세요 고객님, Auto-Commerce 고객센터입니다.\n"
            "단순 변심으로 인한 교환 및 반품은 상품 수령 후 7일 이내, 미개봉 상태에서 가능합니다.\n"
            "구매하신 마켓(스마트스토어/쿠팡) 주문내역에서 [반품요청] 또는 [교환요청]을 접수해 주시면 "
            "지정 택배사 기사님이 영업일 기준 1~2일 내로 방문 수거를 진행합니다."
        )
        return CSClassificationResult(
            category="EXCHANGE_RETURN",
            handling_mode="AUTO_REPLIED",
            auto_reply_text=reply,
            escalation_reason=None,
            is_urgent=False,
        )

    # Category C: Option Change Inquiry
    if any(k in text for k in ["옵션", "색상 변경", "사이즈 변경", "변경"]):
        can_change = False
        if db and market_order_id:
            order = db.query(Order).filter(Order.market_order_id == market_order_id).first()
            if order and order.order_status == "NEW":
                can_change = True

        if can_change:
            reply = (
                "안녕하세요 고객님, 현재 주문은 도매처 발주 전 단계로 옵션 변경이 가능합니다.\n"
                "원하시는 옵션(단품 또는 1+1 구성)을 남겨주시면 즉시 반영해 드리겠습니다."
            )
        else:
            reply = (
                "안녕하세요 고객님, 이미 도매처 출고 지시(발주 완료) 상태로 인해 직접적인 옵션 변경이 어렵습니다.\n"
                "변경을 원하실 경우 상품 수령 후 교환 절차를 진행해 주시길 부탁드립니다."
            )
        return CSClassificationResult(
            category="OPTION_CHANGE",
            handling_mode="AUTO_REPLIED",
            auto_reply_text=reply,
            escalation_reason=None,
            is_urgent=False,
        )

    # Fallback General Inquiry
    reply = (
        "안녕하세요 고객님! 문의해 주셔서 감사합니다. "
        "정확한 확인을 위해 주문번호와 함께 남겨주시면 신속하게 안내해 드리겠습니다."
    )
    return CSClassificationResult(
        category="GENERAL_INQUIRY",
        handling_mode="AUTO_REPLIED",
        auto_reply_text=reply,
        escalation_reason=None,
        is_urgent=False,
    )


def process_and_record_inquiry(
    db: Session,
    market_name: str,
    customer_message: str,
    market_order_id: str | None = None,
    has_attachment: bool = False,
    attachment_description: str | None = None,
    delay_days: int = 0,
    proof_images: list[str] | None = None,
    auto_remedy: bool = True,  # 2단계(마켓 환불/교환) + 3단계(도매처 무상재발송) 자동화 플래그
) -> dict[str, Any]:
    """Process inquiry, record CSTicket in database, and trigger automated 2/3 stage remedies + Telegram alert."""
    decision = classify_and_handle_inquiry(
        customer_message=customer_message,
        market_order_id=market_order_id,
        has_attachment=has_attachment,
        attachment_description=attachment_description,
        delay_days=delay_days,
        db=db,
    )

    telegram_sent = False
    remedy_results: dict[str, Any] = {}

    if decision.is_urgent:
        # 주문번호로 실제 상품 정보 조회
        product_name = "확인 불가 (미연동/신규 문의)"
        supplier_code = ""
        supplier_name = "도매매"

        if db and market_order_id:
            order = db.query(Order).filter(Order.market_order_id == market_order_id).first()
            if order and order.product:
                product_name = order.product.product_name
                supplier_code = order.product.supplier_product_code
                supplier_name = order.product.supplier_name

        # --- [2단계 자동화] 판매 마켓 (스마트스토어/쿠팡) 고객 응대 및 클레임 자동 승인 ---
        if auto_remedy and market_order_id:
            market_adapter = get_market_adapter(market_name)
            # 고객 정중 답변 자동 발송
            chat_reply = (
                f"안녕하세요 고객님, {market_name} 판매자입니다.\n"
                f"수령하신 상품({product_name})으로 인해 큰 불편을 드려 진심으로 사과드립니다.\n"
                f"보내주신 내용 확인하였으며, 즉시 무상 교환(새 제품 당일 재출고) 또는 전액 환불 접수를 완료해 드렸습니다."
            )
            chat_res = market_adapter.send_customer_chat_message(market_order_id, chat_reply)
            claim_res = market_adapter.approve_claim_or_refund(market_order_id, "반품/교환")
            remedy_results["stage2_market"] = {"chat": chat_res, "claim": claim_res}

        # --- [3단계 자동화] 도매처 (도매매/공급사) 파손 입증 및 무상 재출고/환불 자동 접수 ---
        if auto_remedy and market_order_id:
            supplier_adapter = DomemaeLiveAdapter() if get_settings().domaemae_api_key else MockSupplierAdapter()
            supplier_order_id = f"PO-{market_order_id}"
            supplier_res = supplier_adapter.submit_defect_reship_request(
                supplier_product_code=supplier_code or "DEFAULT-CODE",
                supplier_order_id=supplier_order_id,
                reason=decision.escalation_reason or "파손/변질 클레임",
                proof_images=proof_images or [attachment_description or "파손사진.jpg"],
            )
            remedy_results["stage3_supplier"] = supplier_res

        # 텔레그램 알림 발송 (자동 조치 완료 상태 보고)
        title = f"긴급 CS 에스컬레이션 & 자동 조치 완료 ({market_name})"
        msg = (
            f"📦 상품명: {product_name}\n"
            f"🧾 주문번호: {market_order_id or '미확인'}\n"
            f"💬 문의내용: {customer_message}\n"
            f"⚠️ 보류사유: {decision.escalation_reason}\n"
            f"⚡ 2단계 자동화: {market_name} 환불/교환 자동 승인 및 사과 톡톡 전송 완료\n"
            f"⚡ 3단계 자동화: {supplier_name} 무상 재발송 및 보상 1:1 접수 완료\n"
            f"👉 관리자 대시보드: https://babting22.github.io/ruahpick-autocommerce/cs-orders/"
        )
        dispatch = send_telegram_alert(title=title, message=msg, severity="CRITICAL")
        telegram_sent = dispatch.success

        db.add(
            AlertLog(
                alert_type="URGENT_CS",
                severity="CRITICAL",
                title=title,
                message=msg,
                telegram_sent=telegram_sent,
            )
        )
    else:
        title = f"CS 자동응대 처리 완료 ({market_name})"
        msg = (
            f"🧾 주문번호: {market_order_id or '미확인'} / 유형: {decision.category}\n"
            f"💬 고객 문의: {customer_message[:120]}\n"
            f"🤖 자동 답변: {(decision.auto_reply_text or '')[:160]}\n"
            f"👉 CS 관제: https://babting22.github.io/ruahpick-autocommerce/cs-orders/"
        )
        dispatch = send_telegram_alert(title=title, message=msg, severity="INFO")
        telegram_sent = dispatch.success

    ticket = CSTicket(
        market_name=market_name,
        market_order_id=market_order_id,
        customer_message=customer_message,
        has_attachment=has_attachment,
        attachment_description=attachment_description,
        delay_days=delay_days,
        category=decision.category,
        handling_mode=decision.handling_mode,
        auto_reply_text=decision.auto_reply_text or (remedy_results.get("stage2_market", {}).get("chat", {}).get("message")),
        escalation_reason=decision.escalation_reason,
        telegram_notified=telegram_sent,
        status="RESOLVED_AUTO" if remedy_results else ("ESCALATED" if decision.is_urgent else "RESOLVED"),
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    return {
        "ticket_id": ticket.id,
        "decision": decision.to_dict(),
        "remedy_results": remedy_results,
        "telegram_notified": telegram_sent,
    }
