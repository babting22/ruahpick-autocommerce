"""[Module 1] Trend Sourcing & Product Filtering Engine (sourcing_engine.py).

Enforces hardcoded Fail-Safe admission rules:
1. Supplier stock_qty >= 50
2. Expected net margin rate >= 25.0% (passes Module 2 pricing formula)
3. KC certification number required for 전기용품 / 생활용품 / 어린이제품
4. Banned trademark/brand/prohibited keywords blacklist check (normalized matching)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.adapters.markets import query_market_price_intel, query_market_seller_count
from app.adapters.suppliers import BaseSupplierAdapter, MockSupplierAdapter, SupplierCandidate
from app.config import BASE_DIR, WORKSPACE_ROOT, get_settings
from app.db.models import Product, ProductRaw
from app.engines.pricing_engine import (
    DEFAULT_TARGET_MARGIN_RATE,
    MarketChannel,
    TaxType,
    build_multi_channel_pricing,
    calculate_profit_breakdown,
)


KC_REQUIRED_CATEGORIES: set[str] = {
    "전기용품",
    "생활용품",
    "어린이제품",
    "유아용품",
    "가전",
    "소형가전",
}

DEFAULT_BANNED_KEYWORDS_PATH = BASE_DIR / "data" / "banned_keywords.json"


def _normalize_text(text: str) -> str:
    """Remove whitespace & punctuation and uppercase to catch obfuscated trademarks."""
    return re.sub(r"[^0-9A-Za-z가-힣]+", "", text or "").upper()


def load_banned_keywords(path: Path = DEFAULT_BANNED_KEYWORDS_PATH) -> list[str]:
    """Load trademark and prohibited keywords from banned_keywords.json."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    words: list[str] = []
    words.extend(data.get("trademarks", []))
    words.extend(data.get("prohibited_claims", []))
    return words


def find_banned_keyword_matches(
    text: str, banned_keywords: Iterable[str]
) -> list[str]:
    """Return all banned keywords found inside text (case/space-insensitive)."""
    normalized_target = _normalize_text(text)
    if not normalized_target:
        return []
    matches: list[str] = []
    for kw in banned_keywords:
        norm_kw = _normalize_text(kw)
        if norm_kw and norm_kw in normalized_target:
            matches.append(kw)
    return matches


def is_kc_required(category: str) -> bool:
    """Check whether the category legally requires a KC certification number."""
    cat_norm = (category or "").strip()
    return any(req in cat_norm for req in KC_REQUIRED_CATEGORIES)


@dataclass
class FilterDecision:
    """Result of running Module 1 Fail-Safe filter rules on a candidate."""

    candidate: SupplierCandidate
    passed: bool
    reject_reasons: list[str] = field(default_factory=list)
    matched_banned_keywords: list[str] = field(default_factory=list)
    naver_hook_price: int | None = None
    naver_main_price: int | None = None
    coupang_hook_price: int | None = None
    coupang_main_price: int | None = None
    expected_margin_rate: float | None = None
    channel_prices: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        data = asdict(self)
        return data


def evaluate_candidate(
    candidate: SupplierCandidate,
    banned_keywords: Iterable[str] | None = None,
    min_stock_qty: int = 50,
    min_margin_rate: float = DEFAULT_TARGET_MARGIN_RATE,
    tax_type: TaxType | str = TaxType.GENERAL,
    max_competitors: int = 10,
    max_cost_to_market_ratio: float = 0.82,
) -> FilterDecision:
    """Evaluate a single supplier candidate against all Fail-Safe sourcing rules.

    Includes Rule 0.5: Blue Ocean filter (market competitor count < 10 stores).
    """
    kw_list = list(banned_keywords) if banned_keywords is not None else load_banned_keywords()
    reasons: list[str] = []

    # Rule 0: 해외직구/해외배송 품목 무조건 차단
    if getattr(candidate, "is_oversea", False):
        reasons.append("해외직구/해외배송 상품 제외 정책 (국내 빠른배송 상품만 소싱)")

    # Rule 0.5: 블루오션 경쟁도 검증 (실제 시중 판매처 10곳 미만 — 가짜 해시 금지)
    is_live_wholesale = str(candidate.supplier_product_code or "").startswith(
        ("DOME-", "OWN-", "ONCH-", "DTOP-", "DSIN-", "CAT-")
    )
    seller_count = candidate.market_seller_count
    already_checked = bool((candidate.specs or {}).get("시장검증출처"))
    live_intel: dict | None = None

    if is_live_wholesale and not already_checked and (seller_count is None or candidate.market_benchmark_price is None):
        real_model = str(candidate.specs.get("모델명") or "")
        live_intel = query_market_price_intel(candidate.raw_name, model_code=real_model)
        if seller_count is None:
            seller_count = live_intel.get("seller_count")
            candidate.market_seller_count = seller_count
        if candidate.market_benchmark_price is None:
            candidate.market_benchmark_price = live_intel.get("benchmark_price")

    if is_live_wholesale and seller_count is None:
        reasons.append(
            "시중 판매처 수 실시간 검증 실패 (미확인 상품 안전 차단)"
        )
    elif seller_count is not None and seller_count >= max_competitors:
        reasons.append(
            f"경쟁 과열 레드오션 상품 제외 (동일 상품 판매처 {seller_count:,}곳 >= 기준 {max_competitors}곳 미만)"
        )

    # Rule 1: Supplier stock >= 50
    if candidate.stock_qty < min_stock_qty:
        reasons.append(
            f"재고 수량 부족 (현재 {candidate.stock_qty}개 < 최소 기준 {min_stock_qty}개)"
        )

    # Rule 3: KC certification check for regulated categories
    if is_kc_required(candidate.category):
        cert = (candidate.kc_cert_number or "").strip()
        if len(cert) < 5:
            reasons.append(
                f"KC 인증번호 누락 (대상 카테고리: {candidate.category})"
            )

    # Rule 4: Banned trademark / brand / prohibited claim check
    matched_banned = find_banned_keyword_matches(candidate.raw_name, kw_list)
    if matched_banned:
        reasons.append(
            f"금칙어/상표권 침해 위험 감지 ({', '.join(matched_banned)})"
        )

    # Rule 2: Expected net margin rate >= 25% via Module 2 pricing formula
    naver_hook = naver_main = coupang_hook = coupang_main = None
    expected_margin = None
    channel_prices: dict = {}

    if candidate.supply_price <= 0:
        reasons.append("유효하지 않은 공급가 (0원 이하)")
    else:
        plans = build_multi_channel_pricing(
            supply_price=candidate.supply_price,
            supply_shipping_fee=candidate.supply_shipping_fee,
            target_margin_rate=min_margin_rate,
            tax_type=tax_type,
        )
        naver_plan = plans[MarketChannel.NAVER.value]
        coupang_plan = plans[MarketChannel.COUPANG.value]

        naver_hook = naver_plan.hook_option.sale_price
        naver_main = naver_plan.main_option.sale_price
        coupang_hook = coupang_plan.hook_option.sale_price
        coupang_main = coupang_plan.main_option.sale_price
        expected_margin = naver_plan.hook_option.net_margin_rate
        channel_prices = {
            "NAVER": naver_plan.to_dict(),
            "COUPANG": coupang_plan.to_dict(),
        }

        # Rule 2.4: 무료배송 구조에 부적합한 초저가 단품(공급가 4,000원 미만 + 배송비 2,500원 이상) 차단
        if is_live_wholesale and candidate.supply_price < 4000 and candidate.supply_shipping_fee >= 2500:
            reasons.append(
                f"초저가 단품 무료배송 부적합 차단: 공급가({candidate.supply_price:,}원) 대비 "
                f"배송비({candidate.supply_shipping_fee:,}원) 비중 과다"
            )

        # Rule 2.5: 시중 소매가 대비 바가지 공급가·역마진·소비자가격 경쟁력 원천 차단
        benchmark_price = candidate.market_benchmark_price
        total_cost = candidate.supply_price + candidate.supply_shipping_fee

        if is_live_wholesale and (benchmark_price is None or benchmark_price <= 0):
            reasons.append(
                "시중 소매가 미확인 차단: 시중 동일상품 가격을 검증할 수 없는 상품 안전 제외"
            )
        elif benchmark_price is not None and benchmark_price > 0:
            cost_ratio = total_cost / benchmark_price
            if total_cost >= benchmark_price:
                reasons.append(
                    f"바가지 공급가 차단: 도매 매입원가+배송비({total_cost:,}원)가 "
                    f"시중 소매가({benchmark_price:,}원)보다 비싸거나 같음"
                )
            elif cost_ratio > max_cost_to_market_ratio:
                reasons.append(
                    f"가격 경쟁력 미달(바가지 원가): 매입총원가({total_cost:,}원)가 "
                    f"시중 소매가({benchmark_price:,}원)의 {cost_ratio * 100:.1f}%로 "
                    f"기준({max_cost_to_market_ratio * 100:.0f}% 이하) 초과"
                )

            # 소비자 최종 판매가(무료배송) 경쟁력 상한: 시중가(+2만원 미만 배송비 3,000원 감안)의 105% 초과 금지
            market_delivered_cap = int(
                (benchmark_price + (3000 if benchmark_price < 20000 else 0)) * 1.05
            )
            if naver_hook is not None and naver_hook > market_delivered_cap:
                reasons.append(
                    f"소비자 판매가 경쟁력 미달: 당사 무료배송가({naver_hook:,}원)가 "
                    f"시중 동일상품 기준 상한({market_delivered_cap:,}원) 초과"
                )

            ceiling_breakdown = calculate_profit_breakdown(
                sale_price=benchmark_price,
                total_cost=total_cost,
                channel=MarketChannel.NAVER,
                tax_type=tax_type,
            )
            expected_margin = ceiling_breakdown.net_margin_rate
            if ceiling_breakdown.net_margin_rate < min_margin_rate:
                reasons.append(
                    f"시장 기준가({benchmark_price:,}원) 대비 예상 순마진율 미달 "
                    f"({ceiling_breakdown.net_margin_rate:.2f}% < {min_margin_rate:.1f}%)"
                )
        elif not (naver_plan.passes_sourcing_margin and coupang_plan.passes_sourcing_margin):
            reasons.append(
                f"예상 순마진율 기준 미달 (기준 {min_margin_rate:.1f}% 이상 필요)"
            )

    return FilterDecision(
        candidate=candidate,
        passed=len(reasons) == 0,
        reject_reasons=reasons,
        matched_banned_keywords=matched_banned,
        naver_hook_price=naver_hook,
        naver_main_price=naver_main,
        coupang_hook_price=coupang_hook,
        coupang_main_price=coupang_main,
        expected_margin_rate=expected_margin,
        channel_prices=channel_prices,
    )


SOURCING_SCHEDULE_STATE_PATH = WORKSPACE_ROOT / "sourcing_schedule_state.json"

SOURCING_CRITERIA_LABELS: list[str] = [
    "국내 빠른배송 (해외직구 차단)",
    "판매처 10곳 미만 블루오션",
    "시중 소매가 82% 이하 (바가지 도매가 차단)",
    "순마진율 10% 이상 (원가·택배·스토어·카드수수료 제외)",
    "공급사 재고 50개 이상",
    "KC 안전인증 · 상표권 블랙리스트 검증",
]

# Fallback season-aware keyword pools (used when Naver DataLab is unreachable or to top up wide scans)
SEASONAL_NICHE_KEYWORD_POOLS: dict[str, list[str]] = {
    "winter": [
        "빨래건조대",
        "멀티탭",
        "텀블러",
        "다이어리",
        "보온도시락",
        "난방텐트",
        "독서대",
        "식기건조대",
        "스노우체인",
        "무선 미니 가습기",
        "충전식 센서 무드등",
        "규조토 소프트 발매트",
        "미니 온풍기",
        "핫팩",
        "발열조끼",
    ],
    "spring": [
        "빨래건조대",
        "멀티탭",
        "텀블러",
        "식기건조대",
        "독서대",
        "차량용 공기청정기",
        "충전식 무선 청소기",
        "규조토 소프트 발매트",
        "전동 스핀 청소기",
        "접이식 캠핑 테이블",
        "실리콘 주방 정리함",
        "자석 현관 수납함",
        "행거",
        "충전식 센서 무드등",
        "무선 미니 가습기",
    ],
    "summer": [
        "빨래건조대",
        "멀티탭",
        "텀블러",
        "식기건조대",
        "탁상용 무선 선풍기",
        "냉감 쿨링 방석",
        "미니 제습기",
        "모기퇴치 LED 램프",
        "차량용 햇빛가리개",
        "접이식 보냉백",
        "실리콘 주방 정리함",
        "규조토 소프트 발매트",
        "행거",
        "충전식 센서 무드등",
        "독서대",
    ],
    "autumn": [
        "빨래건조대",
        "멀티탭",
        "텀블러",
        "보온도시락",
        "독서대",
        "식기건조대",
        "무선 미니 가습기",
        "충전식 센서 무드등",
        "캠핑 폴딩박스",
        "전동 스핀 청소기",
        "규조토 소프트 발매트",
        "미니 전기포트",
        "접이식 빨래바구니",
        "행거",
        "다이어리",
    ],
}

DEFAULT_AUTO_KEYWORD_COUNT = 18


def get_kst_now() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=9)


def get_next_kst_midnight(now_kst: datetime | None = None) -> datetime:
    cur = now_kst or get_kst_now()
    return (cur + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def _select_seasonal_fallback_keywords(cur: datetime, count: int) -> list[str]:
    month = cur.month
    if month in (11, 12, 1, 2):
        pool = SEASONAL_NICHE_KEYWORD_POOLS["winter"]
    elif month in (3, 4, 5):
        pool = SEASONAL_NICHE_KEYWORD_POOLS["spring"]
    elif month in (6, 7, 8):
        pool = SEASONAL_NICHE_KEYWORD_POOLS["summer"]
    else:
        pool = SEASONAL_NICHE_KEYWORD_POOLS["autumn"]

    day_seed = cur.timetuple().tm_yday
    selected: list[str] = []
    for i in range(min(count, len(pool))):
        kw = pool[(day_seed + i) % len(pool)]
        if kw not in selected:
            selected.append(kw)
    return selected


def select_criteria_matching_keywords_with_meta(
    now_kst: datetime | None = None,
    count: int = DEFAULT_AUTO_KEYWORD_COUNT,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Select wide trending keywords from live Naver DataLab Shopping Insight (+ seasonal top-up)."""
    from app.adapters.trends import fetch_naver_datalab_trending_keywords

    cur = now_kst or get_kst_now()
    live = fetch_naver_datalab_trending_keywords(
        now_kst=cur,
        max_keywords=count,
        force_refresh=force_refresh,
    )
    fallback = _select_seasonal_fallback_keywords(cur, count)

    if live.get("ok") and live.get("keywords"):
        merged = list(live["keywords"])
        seen = {re.sub(r"\s+", "", k).upper() for k in merged}
        for kw in fallback:
            if len(merged) >= count:
                break
            nk = re.sub(r"\s+", "", kw).upper()
            if nk not in seen:
                seen.add(nk)
                merged.append(kw)
        return {
            "keywords": merged[:count],
            "source": "NAVER_DATALAB_LIVE",
            "date_range": live.get("date_range"),
            "by_category": live.get("by_category") or {},
            "excluded_samples": live.get("excluded_samples") or [],
        }

    return {
        "keywords": fallback[:count],
        "source": "FALLBACK_SEASONAL",
        "date_range": None,
        "by_category": {"계절추천": fallback[:count]},
        "excluded_samples": [],
    }


def select_criteria_matching_keywords(
    now_kst: datetime | None = None,
    count: int = DEFAULT_AUTO_KEYWORD_COUNT,
    force_refresh: bool = False,
) -> list[str]:
    """Automatically select daily trending keywords from Naver DataLab Shopping Insight (with fallback)."""
    meta = select_criteria_matching_keywords_with_meta(
        now_kst=now_kst,
        count=count,
        force_refresh=force_refresh,
    )
    return list(meta["keywords"])


def load_sourcing_schedule_state() -> dict[str, Any]:
    """Load last automated midnight sourcing run metadata from disk."""
    kw_meta = select_criteria_matching_keywords_with_meta()
    default_keywords = kw_meta["keywords"]
    next_midnight = get_next_kst_midnight()
    base: dict[str, Any] = {
        "schedule_active": True,
        "catchup_guard_active": True,
        "cron_label": "매일 한국시간 00:00 (Asia/Seoul)",
        "next_run_kst": next_midnight.strftime("%Y-%m-%d %H:%M:%S KST"),
        "last_run_kst": None,
        "last_auto_cycle_date_kst": None,
        "last_trigger_type": None,
        "searched_keywords": default_keywords,
        "recommended_keywords": default_keywords,
        "keyword_source": kw_meta["source"],
        "keyword_categories": kw_meta["by_category"],
        "datalab_date_range": kw_meta["date_range"],
        "approved_keywords": [],
        "last_summary": None,
        "criteria": SOURCING_CRITERIA_LABELS,
    }
    if SOURCING_SCHEDULE_STATE_PATH.exists():
        try:
            saved = json.loads(SOURCING_SCHEDULE_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                base.update(saved)
        except Exception:
            pass
    base["catchup_guard_active"] = True
    base["recommended_keywords"] = default_keywords
    base["keyword_source"] = kw_meta["source"]
    base["keyword_categories"] = kw_meta["by_category"]
    base["datalab_date_range"] = kw_meta["date_range"]
    base["next_run_kst"] = next_midnight.strftime("%Y-%m-%d %H:%M:%S KST")
    base["criteria"] = SOURCING_CRITERIA_LABELS
    return base


def has_midnight_sourcing_run_today_in_db(
    db: Session,
    now_kst: datetime | None = None,
) -> bool:
    """Check persistent DB (PostgreSQL/SQLite) AlertLog so ephemeral container restarts never re-run today's cycle."""
    from app.db.models import AlertLog

    cur = now_kst or get_kst_now()
    # Treat cur's calendar date (Y-M-D) as KST wall-clock date: KST 00:00 == UTC prev day 15:00
    kst_midnight_naive = datetime(cur.year, cur.month, cur.day, 0, 0, 0)
    utc_midnight_naive = kst_midnight_naive - timedelta(hours=9)
    utc_midnight = utc_midnight_naive.replace(tzinfo=timezone.utc)

    rows = (
        db.query(AlertLog.created_at)
        .filter(AlertLog.alert_type == "MIDNIGHT_SOURCING")
        .order_by(AlertLog.created_at.desc())
        .limit(10)
        .all()
    )
    for (created_at,) in rows:
        if created_at is None:
            continue
        if created_at.tzinfo is not None:
            if created_at.astimezone(timezone.utc) >= utc_midnight:
                return True
        else:
            if created_at >= utc_midnight_naive:
                return True
    return False


def needs_today_midnight_catchup(
    now_kst: datetime | None = None,
    state: dict[str, Any] | None = None,
    db: Session | None = None,
) -> bool:
    """Return True if today's KST calendar date has not yet executed an automated midnight/catch-up cycle."""
    cur = now_kst or get_kst_now()
    today_str = cur.strftime("%Y-%m-%d")
    current_state = state if state is not None else load_sourcing_schedule_state()
    last_auto_date = current_state.get("last_auto_cycle_date_kst")
    if last_auto_date == today_str:
        return False
    if db is not None and has_midnight_sourcing_run_today_in_db(db, cur):
        return False
    return True


def save_sourcing_schedule_state(
    searched_keywords: list[str],
    approved_keywords: list[str],
    summary: dict[str, Any],
    trigger_type: str = "AUTO_MIDNIGHT_KST",
    expired_count: int = 0,
) -> dict[str, Any]:
    """Persist metadata of the latest sourcing execution for dashboard display."""
    now_kst = get_kst_now()
    today_str = now_kst.strftime("%Y-%m-%d")
    next_midnight = get_next_kst_midnight(now_kst)
    prev_state = load_sourcing_schedule_state()
    is_auto_cycle = trigger_type in (
        "AUTO_MIDNIGHT_KST",
        "CATCHUP_MISSED_MIDNIGHT",
        "CATCHUP_AFTER_SLEEP",
        "MANUAL_MIDNIGHT_CYCLE",
    )
    last_auto_date = today_str if is_auto_cycle else prev_state.get("last_auto_cycle_date_kst")

    kw_meta = select_criteria_matching_keywords_with_meta(now_kst)
    payload: dict[str, Any] = {
        "schedule_active": True,
        "catchup_guard_active": True,
        "cron_label": "매일 한국시간 00:00 (Asia/Seoul)",
        "last_run_kst": now_kst.strftime("%Y-%m-%d %H:%M:%S KST"),
        "last_auto_cycle_date_kst": last_auto_date,
        "next_run_kst": next_midnight.strftime("%Y-%m-%d %H:%M:%S KST"),
        "last_trigger_type": trigger_type,
        "searched_keywords": searched_keywords,
        "recommended_keywords": kw_meta["keywords"],
        "keyword_source": kw_meta["source"],
        "keyword_categories": kw_meta["by_category"],
        "datalab_date_range": kw_meta["date_range"],
        "approved_keywords": approved_keywords,
        "last_summary": {
            "total_scanned": int(summary.get("total_scanned", 0)),
            "approved_count": int(summary.get("approved_count", 0)),
            "rejected_count": int(summary.get("rejected_count", 0)),
            "expired_count": int(expired_count),
        },
        "criteria": SOURCING_CRITERIA_LABELS,
    }
    try:
        SOURCING_SCHEDULE_STATE_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        print(f"Failed to write sourcing_schedule_state.json: {e}")
    return payload


def run_sourcing_pipeline(
    db: Session,
    keywords: list[str] | None = None,
    adapter: BaseSupplierAdapter | None = None,
    tax_type: TaxType | str | None = None,
    record_schedule_state: bool = False,
    trigger_type: str = "MANUAL_AUTO_CRITERIA",
    expired_count: int = 0,
) -> dict:
    """Fetch candidates, filter them, persist to products_raw & promote approved to products."""
    resolved_keywords = [k.strip() for k in (keywords or []) if k and k.strip()]
    if not resolved_keywords:
        resolved_keywords = select_criteria_matching_keywords()
    keywords = resolved_keywords
    settings = get_settings()
    if adapter is not None:
        supplier = adapter
    else:
        from app.adapters.catalog_supplier import CatalogSupplierAdapter
        from app.adapters.suppliers import (
            DomemaeLiveAdapter,
            MultiSupplierAdapter,
            OwnerclanLiveAdapter,
        )
        from app.db.models import SupplierCatalogItem

        live_adapters: list[BaseSupplierAdapter] = []
        if settings.domaemae_api_key:
            live_adapters.append(DomemaeLiveAdapter(api_key=settings.domaemae_api_key))
        if settings.ownerclan_username and settings.ownerclan_password:
            live_adapters.append(
                OwnerclanLiveAdapter(
                    username=settings.ownerclan_username,
                    password=settings.ownerclan_password,
                )
            )
        if db.query(SupplierCatalogItem.id).first() is not None:
            live_adapters.append(CatalogSupplierAdapter())
        if len(live_adapters) > 1:
            supplier = MultiSupplierAdapter(live_adapters)
        elif len(live_adapters) == 1:
            supplier = live_adapters[0]
        else:
            supplier = MockSupplierAdapter()
    tx = TaxType(tax_type or settings.tax_type)
    banned = load_banned_keywords()

    candidates = supplier.fetch_trending_candidates(keywords)
    approved_items: list[dict] = []
    rejected_items: list[dict] = []

    for candidate in candidates:
        decision = evaluate_candidate(
            candidate=candidate,
            banned_keywords=banned,
            min_stock_qty=settings.min_sourcing_stock_qty,
            min_margin_rate=settings.default_target_margin_rate,
            tax_type=tx,
        )

        # Upsert into products_raw
        raw_row = (
            db.query(ProductRaw)
            .filter(
                ProductRaw.supplier_name == candidate.supplier_name,
                ProductRaw.supplier_product_code == candidate.supplier_product_code,
            )
            .first()
        )
        if raw_row is None:
            raw_row = ProductRaw(
                supplier_name=candidate.supplier_name,
                supplier_product_code=candidate.supplier_product_code,
                raw_name=candidate.raw_name,
                category=candidate.category,
                supply_price=candidate.supply_price,
                supply_shipping_fee=candidate.supply_shipping_fee,
                stock_qty=candidate.stock_qty,
                kc_cert_number=candidate.kc_cert_number,
                image_urls=candidate.image_urls,
                specs=candidate.specs,
                trend_keyword=candidate.trend_keyword,
                filter_passed=decision.passed,
                reject_reasons=decision.reject_reasons,
            )
            db.add(raw_row)
        else:
            raw_row.stock_qty = candidate.stock_qty
            raw_row.supply_price = candidate.supply_price
            raw_row.filter_passed = decision.passed
            raw_row.reject_reasons = decision.reject_reasons

        if decision.passed:
            existing_prod = (
                db.query(Product)
                .filter(
                    Product.supplier_name == candidate.supplier_name,
                    Product.supplier_product_code == candidate.supplier_product_code,
                )
                .first()
            )
            if existing_prod is None:
                product = Product(
                    supplier_name=candidate.supplier_name,
                    supplier_product_code=candidate.supplier_product_code,
                    product_name=candidate.raw_name,
                    category=candidate.category,
                    supply_price=candidate.supply_price,
                    supply_shipping_fee=candidate.supply_shipping_fee,
                    hook_option_price=decision.naver_hook_price or 0,
                    main_option_price=decision.naver_main_price or 0,
                    expected_margin_rate=decision.expected_margin_rate or 0.0,
                    stock_qty=candidate.stock_qty,
                    kc_cert_number=candidate.kc_cert_number,
                    channel_prices=decision.channel_prices,
                    specs=candidate.specs,
                    image_urls=candidate.image_urls,
                    status="PENDING",
                )
                db.add(product)
            else:
                existing_prod.stock_qty = candidate.stock_qty
                existing_prod.supply_price = candidate.supply_price
                existing_prod.hook_option_price = decision.naver_hook_price or existing_prod.hook_option_price
                existing_prod.main_option_price = decision.naver_main_price or existing_prod.main_option_price
                existing_prod.expected_margin_rate = decision.expected_margin_rate or existing_prod.expected_margin_rate
                existing_prod.channel_prices = decision.channel_prices

            approved_items.append(decision.to_dict())
        else:
            rejected_items.append(decision.to_dict())

    db.commit()
    result = {
        "keywords": keywords,
        "total_scanned": len(candidates),
        "approved_count": len(approved_items),
        "rejected_count": len(rejected_items),
        "approved": approved_items,
        "rejected": rejected_items,
    }
    if record_schedule_state:
        approved_kws = list(
            dict.fromkeys(
                [
                    item.get("candidate", {}).get("trend_keyword") or ""
                    for item in approved_items
                    if item.get("candidate", {}).get("trend_keyword")
                ]
            )
        )
        result["schedule_state"] = save_sourcing_schedule_state(
            searched_keywords=keywords,
            approved_keywords=approved_kws,
            summary=result,
            trigger_type=trigger_type,
            expired_count=expired_count,
        )

        # Send live Telegram sourcing report (both manual runs & KST 00:00 auto cycle)
        from app.adapters.notifications import send_telegram_alert

        trigger_label = (
            "자정(KST 00:00) 자동 소싱"
            if "MIDNIGHT" in trigger_type
            else "소싱 엔진 수동 실행"
        )
        lines = [
            f"🔎 검색 키워드: {', '.join(keywords)}",
            f"📊 결과: 스캔 {len(candidates)}건 · 합격 {len(approved_items)}건 · 탈락 {len(rejected_items)}건"
            + (f" · 이전 미승인 정리 {expired_count}건" if expired_count else ""),
        ]
        if approved_items:
            lines.append("\n✨ 합격 상품:")
            for item in approved_items[:5]:
                c = item.get("candidate") or {}
                bench = c.get("market_benchmark_price")
                bench_txt = f" / 시중가 {bench:,}원" if bench else ""
                lines.append(
                    f"• {c.get('raw_name', '')[:34]}\n"
                    f"  판매가 {item.get('naver_hook_price', 0):,}원 (마진 {item.get('expected_margin_rate', 0)}%{bench_txt}, 판매처 {c.get('market_seller_count', '?')}곳)"
                )
        else:
            lines.append("\nℹ️ 조건(블루오션 <10곳 · 바가지 원가 차단 · 순마진 10%↑)을 모두 충족한 신규 상품이 없었습니다.")
        lines.append("\n👉 대시보드: https://babting22.github.io/ruahpick-autocommerce/products/")

        dispatch = send_telegram_alert(
            title=f"{trigger_label} 완료 ({len(approved_items)}건 합격)",
            message="\n".join(lines),
            severity="SUCCESS" if approved_items else "INFO",
        )
        result["telegram_notified"] = dispatch.success
    return result
