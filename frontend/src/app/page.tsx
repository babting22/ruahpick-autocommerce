"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  CreditCard,
  DollarSign,
  Megaphone,
  Percent,
  RefreshCw,
  ShoppingBag,
  TrendingUp,
} from "lucide-react";
import { api, DashboardSummary, formatKRW } from "@/lib/api";

export default function DashboardPage() {
  const [period, setPeriod] = useState<"daily" | "weekly" | "monthly">("monthly");
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async (p: "daily" | "weekly" | "monthly") => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getDashboardSummary(p);
      setData(res);
    } catch (err: any) {
      setError(
        err?.message ||
          "백엔드 API(http://127.0.0.1:8000)에 연결할 수 없습니다. FastAPI 서버를 먼저 실행해 주세요."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData(period);
  }, [period, loadData]);

  const handleResolveAlert = async (alertId: string) => {
    await api.resolveAlert(alertId);
    loadData(period);
  };

  const maxDailyRevenue = Math.max(
    1,
    ...(data?.daily_trend.map((d) => d.revenue) || [1])
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">
            통합 정산 및 순이익 대시보드
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            스마트스토어 · 쿠팡 실시간 매출, 매입원가, 수수료, 광고비 및 실질 순수익 현황
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1 shadow-sm">
            {(["daily", "weekly", "monthly"] as const).map((p) => (
              <button
                key={p}
                onClick={() => setPeriod(p)}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                  period === p
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {p === "daily" ? "일별" : p === "weekly" ? "주별 (7일)" : "월별 (30일)"}
              </button>
            ))}
          </div>
          <button
            onClick={() => loadData(period)}
            className="p-2 rounded-xl bg-white border border-slate-200 text-slate-600 hover:text-slate-900 shadow-sm"
            title="새로고침"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm flex items-center gap-3">
          <AlertTriangle className="w-5 h-5 shrink-0 text-rose-600" />
          <div>
            <div className="font-semibold">백엔드 연결 대기 중</div>
            <div className="text-xs mt-0.5">{error}</div>
          </div>
        </div>
      )}

      {/* Critical Alert Banner (품절 임박 / 역마진 / 긴급 CS) */}
      {data && data.alerts.length > 0 && (
        <div className="rounded-2xl bg-gradient-to-r from-rose-600 to-orange-600 text-white p-4 shadow-md">
          <div className="flex items-center justify-between gap-3 mb-2">
            <div className="flex items-center gap-2 font-bold text-sm">
              <AlertTriangle className="w-5 h-5" />
              <span>긴급 운영 경고 {data.alerts.length}건 감지 (품절 임박 / 역마진 락 / 클레임)</span>
            </div>
            <span className="text-xs bg-white/20 px-2.5 py-1 rounded-full font-medium">
              긴급 CS 대기: {data.urgent_cs_count}건
            </span>
          </div>
          <div className="space-y-2">
            {data.alerts.slice(0, 3).map((alert) => (
              <div
                key={alert.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 bg-black/15 rounded-xl px-3.5 py-2.5 text-xs"
              >
                <div>
                  <span className="font-bold mr-2">[{alert.alert_type}]</span>
                  <span className="font-semibold">{alert.title}</span>
                  <p className="text-white/85 mt-0.5">{alert.message}</p>
                </div>
                <button
                  onClick={() => handleResolveAlert(alert.id)}
                  className="shrink-0 px-3 py-1.5 rounded-lg bg-white text-rose-700 font-semibold hover:bg-rose-50 transition-colors"
                >
                  확인 완료
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* KPI Cards */}
      {data && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
            <KpiCard
              title="총 매출액"
              value={formatKRW(data.kpi.total_revenue)}
              sub={`주문 ${data.kpi.order_count}건`}
              icon={DollarSign}
              tone="blue"
            />
            <KpiCard
              title="도매처 매입액"
              value={formatKRW(data.kpi.total_cost)}
              sub="공급가 + 배송비"
              icon={ShoppingBag}
              tone="slate"
            />
            <KpiCard
              title="마켓 수수료"
              value={formatKRW(data.kpi.total_market_fee)}
              sub="네이버 5.8% · 쿠팡 10.8%"
              icon={CreditCard}
              tone="amber"
            />
            <KpiCard
              title="광고비"
              value={formatKRW(data.kpi.total_ad_spend)}
              sub="검색·성과형 합산"
              icon={Megaphone}
              tone="purple"
            />
            <KpiCard
              title="실질 순수익"
              value={formatKRW(data.kpi.real_net_profit)}
              sub="VAT·광고비 차감 후"
              icon={TrendingUp}
              tone="emerald"
              highlight
            />
            <KpiCard
              title="실질 순마진율"
              value={`${data.kpi.net_margin_rate.toFixed(1)}%`}
              sub={data.kpi.net_margin_rate >= 18 ? "안전 (≥ 18%)" : "주의 (< 18%)"}
              icon={Percent}
              tone={data.kpi.net_margin_rate >= 18 ? "emerald" : "rose"}
            />
          </div>

          {/* Charts + Market Comparison */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Daily Revenue & Profit Trend */}
            <div className="lg:col-span-2 bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
              <div className="flex items-center justify-between mb-4">
                <div>
                  <h2 className="font-bold text-base text-slate-900">
                    일별 매출 및 순수익 추이
                  </h2>
                  <p className="text-xs text-slate-500">
                    파란색: 매출액 / 초록색: 건당 순수익
                  </p>
                </div>
                <div className="text-xs text-slate-500">
                  운영 상품: <strong className="text-slate-900">{data.product_counts.active}</strong> / 전체 {data.product_counts.total}
                </div>
              </div>

              <div className="h-56 flex items-end gap-2 pt-4">
                {data.daily_trend.length === 0 ? (
                  <div className="w-full text-center text-sm text-slate-400 self-center">
                    해당 기간 주문 데이터가 없습니다.
                  </div>
                ) : (
                  data.daily_trend.map((d) => {
                    const revH = Math.max(8, Math.round((d.revenue / maxDailyRevenue) * 100));
                    const profH = Math.max(
                      4,
                      Math.round((Math.max(0, d.net_profit) / maxDailyRevenue) * 100)
                    );
                    return (
                      <div
                        key={d.date}
                        className="flex-1 flex flex-col items-center gap-1 group"
                      >
                        <div className="w-full flex items-end justify-center gap-1 h-44">
                          <div
                            style={{ height: `${revH}%` }}
                            className="w-2/5 bg-blue-500/85 hover:bg-blue-600 rounded-t-md transition-all"
                            title={`${d.date} 매출: ${formatKRW(d.revenue)}`}
                          />
                          <div
                            style={{ height: `${profH}%` }}
                            className="w-2/5 bg-emerald-500/90 hover:bg-emerald-600 rounded-t-md transition-all"
                            title={`${d.date} 순이익: ${formatKRW(d.net_profit)}`}
                          />
                        </div>
                        <span className="text-[10px] text-slate-400 truncate max-w-full">
                          {d.date.slice(5)}
                        </span>
                      </div>
                    );
                  })
                )}
              </div>
            </div>

            {/* Market Comparison */}
            <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm flex flex-col justify-between">
              <div>
                <h2 className="font-bold text-base text-slate-900 mb-1">
                  마켓별 실적 비교
                </h2>
                <p className="text-xs text-slate-500 mb-4">
                  스마트스토어 (수수료 5.8%) vs 쿠팡 (수수료 10.8%)
                </p>

                <div className="space-y-4">
                  {(["NAVER", "COUPANG"] as const).map((m) => {
                    const stat = data.market_comparison[m] || {
                      orders: 0,
                      revenue: 0,
                      market_fee: 0,
                      net_profit: 0,
                    };
                    const margin =
                      stat.revenue > 0
                        ? ((stat.net_profit / stat.revenue) * 100).toFixed(1)
                        : "0.0";
                    return (
                      <div
                        key={m}
                        className="p-4 rounded-xl border border-slate-200 bg-slate-50/70"
                      >
                        <div className="flex items-center justify-between mb-2">
                          <span
                            className={`text-xs font-bold px-2.5 py-0.5 rounded-full ${
                              m === "NAVER"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-sky-100 text-sky-800"
                            }`}
                          >
                            {m === "NAVER" ? "네이버 스마트스토어" : "쿠팡 Wing"}
                          </span>
                          <span className="text-xs text-slate-500">
                            {stat.orders}건
                          </span>
                        </div>
                        <div className="grid grid-cols-2 gap-2 text-xs mt-2">
                          <div>
                            <div className="text-slate-400">매출액</div>
                            <div className="font-bold text-slate-900 text-sm">
                              {formatKRW(stat.revenue)}
                            </div>
                          </div>
                          <div>
                            <div className="text-slate-400">순수익 ({margin}%)</div>
                            <div className="font-bold text-emerald-700 text-sm">
                              {formatKRW(stat.net_profit)}
                            </div>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="mt-4 pt-3 border-t border-slate-100 grid grid-cols-4 gap-2 text-center text-xs">
                <div className="p-2 rounded-lg bg-emerald-50 text-emerald-800">
                  <div className="font-bold">{data.product_counts.active}</div>
                  <div className="text-[10px]">판매중</div>
                </div>
                <div className="p-2 rounded-lg bg-amber-50 text-amber-800">
                  <div className="font-bold">{data.product_counts.pending}</div>
                  <div className="text-[10px]">승인대기</div>
                </div>
                <div className="p-2 rounded-lg bg-slate-100 text-slate-700">
                  <div className="font-bold">{data.product_counts.out_of_stock}</div>
                  <div className="text-[10px]">일시품절</div>
                </div>
                <div className="p-2 rounded-lg bg-rose-50 text-rose-800">
                  <div className="font-bold">{data.product_counts.halted}</div>
                  <div className="text-[10px]">판매중지</div>
                </div>
              </div>
            </div>
          </div>

          {/* Settlement Calendar + Risk Watchlist */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Settlement Calendar */}
            <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
              <div className="flex items-center gap-2 mb-4">
                <Calendar className="w-5 h-5 text-blue-600" />
                <div>
                  <h2 className="font-bold text-base text-slate-900">
                    마켓별 정산 예정금 캘린더
                  </h2>
                  <p className="text-xs text-slate-500">
                    네이버(빠른정산 D+3) vs 쿠팡(D+14) 입금 예정 스케줄
                  </p>
                </div>
              </div>
              <div className="overflow-x-auto max-h-64 overflow-y-auto">
                <table className="w-full text-xs text-left">
                  <thead className="text-slate-500 border-b border-slate-200 sticky top-0 bg-white">
                    <tr>
                      <th className="py-2 font-semibold">정산 예정일</th>
                      <th className="py-2 font-semibold text-right">스마트스토어</th>
                      <th className="py-2 font-semibold text-right">쿠팡</th>
                      <th className="py-2 font-semibold text-right">합계</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.settlement_calendar.slice(0, 10).map((row) => (
                      <tr key={row.date} className="hover:bg-slate-50">
                        <td className="py-2.5 font-medium text-slate-800">{row.date}</td>
                        <td className="py-2.5 text-right text-emerald-700 font-medium">
                          {row.naver_amount > 0 ? formatKRW(row.naver_amount) : "-"}
                        </td>
                        <td className="py-2.5 text-right text-sky-700 font-medium">
                          {row.coupang_amount > 0 ? formatKRW(row.coupang_amount) : "-"}
                        </td>
                        <td className="py-2.5 text-right font-bold text-slate-900">
                          {formatKRW(row.total_amount)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Risk Products Watchlist */}
            <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
              <div className="flex items-center gap-2 mb-4">
                <AlertTriangle className="w-5 h-5 text-rose-600" />
                <div>
                  <h2 className="font-bold text-base text-slate-900">
                    품절 임박 및 역마진 경고 리스트
                  </h2>
                  <p className="text-xs text-slate-500">
                    재고 5개 미만 또는 순마진율 18% 미만 자동 감지 상품
                  </p>
                </div>
              </div>
              {data.risk_products.length === 0 ? (
                <div className="py-10 text-center text-sm text-emerald-600 flex flex-col items-center gap-2">
                  <CheckCircle2 className="w-8 h-8" />
                  <span>현재 품절 임박 또는 역마진 위험 상품이 없습니다.</span>
                </div>
              ) : (
                <div className="space-y-3">
                  {data.risk_products.map((p) => (
                    <div
                      key={p.id}
                      className="p-3.5 rounded-xl border border-rose-200 bg-rose-50/50 flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <div className="font-semibold text-sm text-slate-900 truncate">
                          {p.product_name}
                        </div>
                        <div className="text-xs text-slate-500 mt-0.5">
                          공급처: {p.supplier_name} · 상태:{" "}
                          <span className="font-bold text-rose-700">{p.status}</span>
                        </div>
                      </div>
                      <div className="text-right shrink-0 text-xs">
                        <div
                          className={`font-bold ${
                            p.stock_qty < 5 ? "text-rose-700" : "text-slate-700"
                          }`}
                        >
                          재고 {p.stock_qty}개
                        </div>
                        <div
                          className={`font-bold ${
                            p.expected_margin_rate < 18 ? "text-rose-700" : "text-emerald-700"
                          }`}
                        >
                          마진 {p.expected_margin_rate.toFixed(1)}%
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function KpiCard({
  title,
  value,
  sub,
  icon: Icon,
  tone,
  highlight = false,
}: {
  title: string;
  value: string;
  sub: string;
  icon: any;
  tone: "blue" | "slate" | "amber" | "purple" | "emerald" | "rose";
  highlight?: boolean;
}) {
  const toneMap = {
    blue: "bg-blue-50 text-blue-600",
    slate: "bg-slate-100 text-slate-600",
    amber: "bg-amber-50 text-amber-600",
    purple: "bg-purple-50 text-purple-600",
    emerald: "bg-emerald-50 text-emerald-600",
    rose: "bg-rose-50 text-rose-600",
  };
  return (
    <div
      className={`rounded-2xl p-4 border shadow-sm ${
        highlight
          ? "bg-slate-900 text-white border-slate-800"
          : "bg-white text-slate-900 border-slate-200"
      }`}
    >
      <div className="flex items-center justify-between mb-2">
        <span
          className={`text-xs font-medium ${
            highlight ? "text-slate-300" : "text-slate-500"
          }`}
        >
          {title}
        </span>
        <div
          className={`w-8 h-8 rounded-lg flex items-center justify-center ${
            highlight ? "bg-emerald-500/20 text-emerald-400" : toneMap[tone]
          }`}
        >
          <Icon className="w-4 h-4" />
        </div>
      </div>
      <div className="text-lg font-extrabold tracking-tight">{value}</div>
      <div
        className={`text-[11px] mt-1 ${
          highlight ? "text-emerald-400" : "text-slate-400"
        }`}
      >
        {sub}
      </div>
    </div>
  );
}
