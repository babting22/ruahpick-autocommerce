"""[Module 2] Dynamic Pricing & Option Structuring Engine (pricing_engine.py).

Implements:
- Free-shipping-inclusive total cost: supply_price (VAT incl.) + supply_shipping_fee
- Channel fee structure: Naver SmartStore (5.8%), Coupang (10.8%)
- Net profit & VAT difference calculation (GENERAL & SIMPLIFIED tax modes)
- Hook Option (Option 1: single unit) + Main Option (Option 2: 1+1 bundled set where
  50% of saved shipping goes to customer discount and 50% to seller net profit)
- Fail-Safe Reverse-Margin Lock: triggers alert & reprice/halt when net margin < 18.0%
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import math
from typing import Literal


class MarketChannel(str, Enum):
    NAVER = "NAVER"
    COUPANG = "COUPANG"


class TaxType(str, Enum):
    GENERAL = "GENERAL"        # 일반과세자 (매출/매입 10% 부가세 차액)
    SIMPLIFIED = "SIMPLIFIED"  # 간이과세자 (소매업 기준 실효 1.5% 부가세)


# 네이버 스마트스토어 실효 수수료: 매출연동 2.0% + 카드/네이버페이 주문관리수수료 3.8% = 합계 5.8%
NAVER_STORE_LINK_FEE_RATE = 0.020
NAVER_CARD_PG_FEE_RATE = 0.038

CHANNEL_FEE_RATES: dict[MarketChannel, float] = {
    MarketChannel.NAVER: round(NAVER_STORE_LINK_FEE_RATE + NAVER_CARD_PG_FEE_RATE, 4),  # 0.058 (5.8%)
    MarketChannel.COUPANG: 0.108,  # 쿠팡 10.8%
}

DEFAULT_TARGET_MARGIN_RATE = 10.0     # 매입원가·택배비·네이버스토어/카드수수료·부가세 제외 실질 순마진 10%
REVERSE_MARGIN_LOCK_THRESHOLD = 5.0   # 역마진 방어 락 5%
SIMPLIFIED_VAT_EFFECTIVE_RATE = 0.015  # 간이과세자 소매업 (10% * 15% = 1.5%)


def ceil_to_100(amount: float) -> int:
    """Round up to the nearest 100 KRW for clean retail pricing."""
    return int(math.ceil(amount / 100.0) * 100)


def round_to_100(amount: float) -> int:
    """Round to the nearest 100 KRW."""
    return int(round(amount / 100.0) * 100)


@dataclass(frozen=True)
class ProfitBreakdown:
    """Detailed margin and profit breakdown for a given price & cost."""

    channel: str
    sale_price: int
    total_cost: int
    market_fee_rate: float
    market_fee: int
    vat_difference: int
    net_profit: int
    net_margin_rate: float
    is_reverse_margin_risk: bool

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class OptionPricingPlan:
    """Complete Hook (1x) + Main (1+1) pricing plan for one channel."""

    channel: str
    supply_price: int
    supply_shipping_fee: int
    free_shipping: bool
    hook_option: ProfitBreakdown
    main_option: ProfitBreakdown
    saved_shipping_fee: int
    customer_bundle_discount: int
    seller_shipping_bonus: int
    passes_sourcing_margin: bool
    reverse_margin_locked: bool

    def to_dict(self) -> dict:
        return {
            "channel": self.channel,
            "supply_price": self.supply_price,
            "supply_shipping_fee": self.supply_shipping_fee,
            "free_shipping": self.free_shipping,
            "hook_option": self.hook_option.to_dict(),
            "main_option": self.main_option.to_dict(),
            "saved_shipping_fee": self.saved_shipping_fee,
            "customer_bundle_discount": self.customer_bundle_discount,
            "seller_shipping_bonus": self.seller_shipping_bonus,
            "passes_sourcing_margin": self.passes_sourcing_margin,
            "reverse_margin_locked": self.reverse_margin_locked,
        }


@dataclass(frozen=True)
class ReverseMarginLockResult:
    """Outcome of checking an existing listing against updated supplier costs."""

    channel: str
    is_locked: bool
    current_hook_price: int
    current_margin_rate: float
    current_net_profit: int
    threshold_margin_rate: float
    recommended_action: Literal["KEEP", "AUTO_REPRICE", "HALT_SALE"]
    recommended_hook_price: int
    recommended_main_price: int
    price_increase_pct: float
    warning_message: str | None

    def to_dict(self) -> dict:
        return asdict(self)


def calculate_profit_breakdown(
    sale_price: int,
    total_cost: int,
    channel: MarketChannel | str,
    tax_type: TaxType | str = TaxType.GENERAL,
    lock_threshold: float = REVERSE_MARGIN_LOCK_THRESHOLD,
) -> ProfitBreakdown:
    """Calculate net profit, VAT difference, and margin rate for a sale price.

    PRD Formula:
        총 원가 = 공급가(VAT포함) + 공급처 배송비
        최종 순이익 = 판매가 - 총 원가 - (판매가 * 채널별 수수료율) - 부가세 차액
    """
    if sale_price <= 0:
        raise ValueError("sale_price must be positive.")
    if total_cost < 0:
        raise ValueError("total_cost cannot be negative.")

    ch = MarketChannel(channel)
    tx = TaxType(tax_type)
    fee_rate = CHANNEL_FEE_RATES[ch]

    market_fee = round(sale_price * fee_rate)
    pre_vat_profit = sale_price - total_cost - market_fee

    if tx == TaxType.GENERAL:
        # Output VAT (sale_price / 11) - Input VAT ((total_cost + market_fee) / 11)
        vat_difference = max(0, round(pre_vat_profit / 11.0))
    else:
        vat_difference = max(0, round(sale_price * SIMPLIFIED_VAT_EFFECTIVE_RATE))

    net_profit = sale_price - total_cost - market_fee - vat_difference
    net_margin_rate = round((net_profit / sale_price) * 100.0, 2)

    return ProfitBreakdown(
        channel=ch.value,
        sale_price=int(sale_price),
        total_cost=int(total_cost),
        market_fee_rate=fee_rate,
        market_fee=int(market_fee),
        vat_difference=int(vat_difference),
        net_profit=int(net_profit),
        net_margin_rate=net_margin_rate,
        is_reverse_margin_risk=net_margin_rate < lock_threshold,
    )


def solve_target_sale_price(
    total_cost: int,
    channel: MarketChannel | str,
    target_margin_rate: float = DEFAULT_TARGET_MARGIN_RATE,
    tax_type: TaxType | str = TaxType.GENERAL,
) -> int:
    """Solve for the minimum 100-KRW-rounded sale price achieving target_margin_rate."""
    if total_cost <= 0:
        raise ValueError("total_cost must be positive.")
    if not (0 < target_margin_rate < 80):
        raise ValueError("target_margin_rate must be between 0 and 80.")

    ch = MarketChannel(channel)
    tx = TaxType(tax_type)
    fee_rate = CHANNEL_FEE_RATES[ch]
    m = target_margin_rate / 100.0

    if tx == TaxType.GENERAL:
        # (10/11) * (P * (1 - r) - C) >= m * P  =>  P * ((1 - r) - 1.1 * m) >= C
        denom = (1.0 - fee_rate) - (1.1 * m)
    else:
        # P * (1 - r - 0.015 - m) >= C
        denom = 1.0 - fee_rate - SIMPLIFIED_VAT_EFFECTIVE_RATE - m

    if denom <= 0:
        raise ValueError(
            f"Target margin {target_margin_rate}% is mathematically infeasible for {ch.value} "
            f"(fee {fee_rate * 100:.1f}%)."
        )

    candidate = ceil_to_100(total_cost / denom)

    # Guarantee rounding doesn't dip below target_margin_rate
    for _ in range(20):
        breakdown = calculate_profit_breakdown(candidate, total_cost, ch, tx)
        if breakdown.net_margin_rate >= target_margin_rate:
            return candidate
        candidate += 100

    return candidate


def build_channel_pricing_plan(
    supply_price: int,
    supply_shipping_fee: int = 3000,
    channel: MarketChannel | str = MarketChannel.NAVER,
    target_margin_rate: float = DEFAULT_TARGET_MARGIN_RATE,
    tax_type: TaxType | str = TaxType.GENERAL,
    min_sourcing_margin: float = DEFAULT_TARGET_MARGIN_RATE,
    lock_threshold: float = REVERSE_MARGIN_LOCK_THRESHOLD,
) -> OptionPricingPlan:
    """Generate Hook (1x) + Main (1+1 bundled) free-shipping pricing plan.

    Rules:
    - All products are free-shipping (supply_shipping_fee baked into cost).
    - Option 1 (Hook): Single unit priced to meet target_margin_rate.
    - Option 2 (Main): 1+1 bundle sharing 1 shipping fee. 50% of saved shipping
      is discounted to the customer; 50% boosts seller net profit.
    """
    if supply_price <= 0:
        raise ValueError("supply_price must be positive.")
    if supply_shipping_fee < 0:
        raise ValueError("supply_shipping_fee cannot be negative.")

    ch = MarketChannel(channel)
    tx = TaxType(tax_type)

    # Option 1 (Hook): single unit with shipping included
    hook_cost = supply_price + supply_shipping_fee
    hook_price = solve_target_sale_price(
        total_cost=hook_cost,
        channel=ch,
        target_margin_rate=target_margin_rate,
        tax_type=tx,
    )
    hook_breakdown = calculate_profit_breakdown(
        sale_price=hook_price,
        total_cost=hook_cost,
        channel=ch,
        tax_type=tx,
        lock_threshold=lock_threshold,
    )

    # Option 2 (Main): 1+1 bundle sharing 1 supplier shipping fee
    saved_shipping = supply_shipping_fee
    customer_discount = round_to_100(saved_shipping * 0.5)
    seller_shipping_bonus = saved_shipping - customer_discount

    main_cost = (supply_price * 2) + supply_shipping_fee
    main_price = max(hook_price + 100, (hook_price * 2) - customer_discount)
    main_breakdown = calculate_profit_breakdown(
        sale_price=main_price,
        total_cost=main_cost,
        channel=ch,
        tax_type=tx,
        lock_threshold=lock_threshold,
    )

    # Fail-Safe: ensure Main option never falls below lock threshold
    if main_breakdown.net_margin_rate < lock_threshold:
        main_price = solve_target_sale_price(
            total_cost=main_cost,
            channel=ch,
            target_margin_rate=target_margin_rate,
            tax_type=tx,
        )
        main_breakdown = calculate_profit_breakdown(
            sale_price=main_price,
            total_cost=main_cost,
            channel=ch,
            tax_type=tx,
            lock_threshold=lock_threshold,
        )

    passes_sourcing = (
        hook_breakdown.net_margin_rate >= min_sourcing_margin
        and main_breakdown.net_margin_rate >= min_sourcing_margin
    )
    reverse_locked = (
        hook_breakdown.is_reverse_margin_risk or main_breakdown.is_reverse_margin_risk
    )

    return OptionPricingPlan(
        channel=ch.value,
        supply_price=supply_price,
        supply_shipping_fee=supply_shipping_fee,
        free_shipping=True,
        hook_option=hook_breakdown,
        main_option=main_breakdown,
        saved_shipping_fee=saved_shipping,
        customer_bundle_discount=customer_discount,
        seller_shipping_bonus=seller_shipping_bonus,
        passes_sourcing_margin=passes_sourcing,
        reverse_margin_locked=reverse_locked,
    )


def build_multi_channel_pricing(
    supply_price: int,
    supply_shipping_fee: int = 3000,
    target_margin_rate: float = DEFAULT_TARGET_MARGIN_RATE,
    tax_type: TaxType | str = TaxType.GENERAL,
) -> dict[str, OptionPricingPlan]:
    """Compute pricing plans simultaneously for Naver SmartStore and Coupang."""
    return {
        MarketChannel.NAVER.value: build_channel_pricing_plan(
            supply_price=supply_price,
            supply_shipping_fee=supply_shipping_fee,
            channel=MarketChannel.NAVER,
            target_margin_rate=target_margin_rate,
            tax_type=tax_type,
        ),
        MarketChannel.COUPANG.value: build_channel_pricing_plan(
            supply_price=supply_price,
            supply_shipping_fee=supply_shipping_fee,
            channel=MarketChannel.COUPANG,
            target_margin_rate=target_margin_rate,
            tax_type=tax_type,
        ),
    }


def evaluate_reverse_margin_lock(
    current_hook_price: int,
    new_supply_price: int,
    new_supply_shipping_fee: int = 3000,
    channel: MarketChannel | str = MarketChannel.NAVER,
    target_margin_rate: float = DEFAULT_TARGET_MARGIN_RATE,
    lock_threshold: float = REVERSE_MARGIN_LOCK_THRESHOLD,
    max_auto_reprice_increase_pct: float = 20.0,
    tax_type: TaxType | str = TaxType.GENERAL,
    prefer_halt: bool = False,
) -> ReverseMarginLockResult:
    """Check whether a supplier cost change violates the 18% reverse-margin lock.

    If net margin drops below 18.0%:
    - Triggers warning & recommends either AUTO_REPRICE (if increase <= 20%)
      or HALT_SALE (if increase > 20% or prefer_halt=True).
    """
    ch = MarketChannel(channel)
    tx = TaxType(tax_type)
    new_total_cost = new_supply_price + new_supply_shipping_fee

    current_breakdown = calculate_profit_breakdown(
        sale_price=current_hook_price,
        total_cost=new_total_cost,
        channel=ch,
        tax_type=tx,
        lock_threshold=lock_threshold,
    )

    recalculated = build_channel_pricing_plan(
        supply_price=new_supply_price,
        supply_shipping_fee=new_supply_shipping_fee,
        channel=ch,
        target_margin_rate=target_margin_rate,
        tax_type=tx,
        lock_threshold=lock_threshold,
    )

    if not current_breakdown.is_reverse_margin_risk:
        return ReverseMarginLockResult(
            channel=ch.value,
            is_locked=False,
            current_hook_price=current_hook_price,
            current_margin_rate=current_breakdown.net_margin_rate,
            current_net_profit=current_breakdown.net_profit,
            threshold_margin_rate=lock_threshold,
            recommended_action="KEEP",
            recommended_hook_price=current_hook_price,
            recommended_main_price=recalculated.main_option.sale_price,
            price_increase_pct=0.0,
            warning_message=None,
        )

    rec_hook = recalculated.hook_option.sale_price
    rec_main = recalculated.main_option.sale_price
    increase_pct = round(((rec_hook - current_hook_price) / current_hook_price) * 100.0, 2)

    if prefer_halt or increase_pct > max_auto_reprice_increase_pct:
        action: Literal["KEEP", "AUTO_REPRICE", "HALT_SALE"] = "HALT_SALE"
    else:
        action = "AUTO_REPRICE"

    warning = (
        f"[역마진 방어 락 발동 - {ch.value}] 현재 순마진율 {current_breakdown.net_margin_rate:.2f}% "
        f"(기준 {lock_threshold:.1f}% 미만, 순이익 {current_breakdown.net_profit:,}원). "
        f"권장 조치: {action} (재계산 미끼가 {rec_hook:,}원, +{increase_pct:.1f}%)"
    )

    return ReverseMarginLockResult(
        channel=ch.value,
        is_locked=True,
        current_hook_price=current_hook_price,
        current_margin_rate=current_breakdown.net_margin_rate,
        current_net_profit=current_breakdown.net_profit,
        threshold_margin_rate=lock_threshold,
        recommended_action=action,
        recommended_hook_price=rec_hook,
        recommended_main_price=rec_main,
        price_increase_pct=increase_pct,
        warning_message=warning,
    )
