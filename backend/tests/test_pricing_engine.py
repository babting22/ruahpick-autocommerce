"""Phase 1 Unit Tests: Module 2 Dynamic Pricing & Reverse-Margin Lock Engine."""

import pytest

from app.engines.pricing_engine import (
    CHANNEL_FEE_RATES,
    MarketChannel,
    REVERSE_MARGIN_LOCK_THRESHOLD,
    TaxType,
    build_channel_pricing_plan,
    build_multi_channel_pricing,
    calculate_profit_breakdown,
    evaluate_reverse_margin_lock,
    solve_target_sale_price,
)


class TestProfitBreakdownFormula:
    def test_naver_general_vat_exact_calculation(self):
        # 공급가 10,000 + 배송비 3,000 = 총원가 13,000, 판매가 20,000 (네이버 5.8%)
        result = calculate_profit_breakdown(
            sale_price=20000,
            total_cost=13000,
            channel=MarketChannel.NAVER,
            tax_type=TaxType.GENERAL,
        )
        expected_fee = round(20000 * 0.058)  # 1,160
        pre_vat = 20000 - 13000 - expected_fee  # 5,840
        expected_vat = round(pre_vat / 11.0)  # 531
        expected_net = pre_vat - expected_vat  # 5,309

        assert result.market_fee == expected_fee
        assert result.vat_difference == expected_vat
        assert result.net_profit == expected_net
        assert result.net_margin_rate == round((expected_net / 20000) * 100, 2)
        assert result.is_reverse_margin_risk is False

    def test_coupang_fee_higher_than_naver_reduces_profit(self):
        naver = calculate_profit_breakdown(25000, 14000, MarketChannel.NAVER)
        coupang = calculate_profit_breakdown(25000, 14000, MarketChannel.COUPANG)

        assert CHANNEL_FEE_RATES[MarketChannel.NAVER] == 0.058
        assert CHANNEL_FEE_RATES[MarketChannel.COUPANG] == 0.108
        assert coupang.market_fee > naver.market_fee
        assert coupang.net_profit < naver.net_profit

    def test_simplified_tax_mode_reduces_vat_burden(self):
        general = calculate_profit_breakdown(25000, 14000, MarketChannel.NAVER, TaxType.GENERAL)
        simplified = calculate_profit_breakdown(
            25000, 14000, MarketChannel.NAVER, TaxType.SIMPLIFIED
        )
        assert simplified.vat_difference < general.vat_difference
        assert simplified.net_profit > general.net_profit


class TestHookAndMainOptionStructuring:
    def test_hook_and_main_bundle_pricing_meets_25pct_margin(self):
        plan = build_channel_pricing_plan(
            supply_price=10000,
            supply_shipping_fee=3000,
            channel=MarketChannel.NAVER,
            target_margin_rate=25.0,
        )
        assert plan.free_shipping is True
        assert plan.passes_sourcing_margin is True
        assert plan.reverse_margin_locked is False
        assert plan.hook_option.net_margin_rate >= 25.0
        # 1+1 합배송: 절약 배송비 3,000원의 50% (1,500원) 고객 할인
        assert plan.saved_shipping_fee == 3000
        assert plan.customer_bundle_discount == 1500
        assert plan.seller_shipping_bonus == 1500
        assert plan.main_option.sale_price == (plan.hook_option.sale_price * 2) - 1500
        # 주력 옵션(1+1)의 순이익은 단품 2건 순이익보다 크며 마진율도 상승
        assert plan.main_option.net_profit > plan.hook_option.net_profit * 2
        assert plan.main_option.net_margin_rate > plan.hook_option.net_margin_rate

    def test_multi_channel_pricing_sets_higher_price_on_coupang(self):
        plans = build_multi_channel_pricing(supply_price=11500, supply_shipping_fee=3000)
        naver = plans["NAVER"]
        coupang = plans["COUPANG"]

        assert coupang.hook_option.sale_price > naver.hook_option.sale_price
        assert coupang.hook_option.net_margin_rate >= 10.0
        assert naver.hook_option.net_margin_rate >= 10.0


class TestReverseMarginFailSafeLock:
    def test_triggers_warning_and_auto_reprice_below_lock_threshold(self):
        # 최초 공급가 10,000 + 배송비 3,000 기준 네이버 미끼가 산출 (10% 순마진)
        initial = build_channel_pricing_plan(10000, 3000, MarketChannel.NAVER, 10.0)
        hook_price = initial.hook_option.sale_price

        # 공급가가 10,000 -> 11,200원으로 상승 (마진율 5% 미만 하락)
        lock = evaluate_reverse_margin_lock(
            current_hook_price=hook_price,
            new_supply_price=11200,
            new_supply_shipping_fee=3000,
            channel=MarketChannel.NAVER,
        )
        assert lock.is_locked is True
        assert lock.current_margin_rate < REVERSE_MARGIN_LOCK_THRESHOLD
        assert lock.recommended_action == "AUTO_REPRICE"
        assert lock.recommended_hook_price > hook_price
        assert lock.warning_message is not None
        assert "역마진 방어 락 발동" in lock.warning_message

    def test_triggers_halt_sale_on_extreme_cost_spike(self):
        initial = build_channel_pricing_plan(10000, 3000, MarketChannel.COUPANG, 10.0)
        hook_price = initial.hook_option.sale_price

        # 공급가 급등 (10,000 -> 15,000): 필요 인상폭이 20% 초과하므로 HALT_SALE 권고
        lock = evaluate_reverse_margin_lock(
            current_hook_price=hook_price,
            new_supply_price=15000,
            new_supply_shipping_fee=3000,
            channel=MarketChannel.COUPANG,
        )
        assert lock.is_locked is True
        assert lock.recommended_action == "HALT_SALE"
        assert lock.price_increase_pct > 20.0

    def test_keeps_price_when_margin_remains_above_lock_threshold(self):
        initial = build_channel_pricing_plan(10000, 3000, MarketChannel.NAVER, 10.0)
        # 소폭 인상 (10,000 -> 10,300): 순마진율 8%대 유지 -> KEEP
        lock = evaluate_reverse_margin_lock(
            current_hook_price=initial.hook_option.sale_price,
            new_supply_price=10300,
            new_supply_shipping_fee=3000,
            channel=MarketChannel.NAVER,
        )
        assert lock.is_locked is False
        assert lock.recommended_action == "KEEP"
        assert lock.warning_message is None

    def test_infeasible_margin_raises_value_error(self):
        with pytest.raises(ValueError):
            solve_target_sale_price(10000, MarketChannel.COUPANG, target_margin_rate=85.0)
