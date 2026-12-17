"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertOctagon,
  Bot,
  CheckCircle2,
  PackageCheck,
  RefreshCw,
  Send,
  Truck,
} from "lucide-react";
import { api, CSTicketRecord, formatKRW, OrderRecord } from "@/lib/api";

export default function CsOrdersPage() {
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [tickets, setTickets] = useState<CSTicketRecord[]>([]);
  const [workerLog, setWorkerLog] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // CS Inquiry Test Form
  const [csMarket, setCsMarket] = useState("NAVER");
  const [csOrderId, setCsOrderId] = useState("NAV-20261213-001");
  const [csMessage, setCsMessage] = useState(
    "어제 주문한 상품 배송이 언제쯤 도착할까요?"
  );
  const [hasAttachment, setHasAttachment] = useState(false);
  const [delayDays, setDelayDays] = useState(0);

  const loadAll = useCallback(async () => {
    const [orderList, ticketList] = await Promise.all([
      api.getOrders().catch(() => []),
      api.getCSTickets().catch(() => []),
    ]);
    setOrders(orderList);
    setTickets(ticketList);
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const triggerWorker = async (
    action: "inventory" | "order" | "tracking"
  ) => {
    setBusy(true);
    try {
      let res: any;
      if (action === "inventory") res = await api.runInventorySync();
      else if (action === "order") res = await api.runAutoOrder();
      else res = await api.runTrackingSync();
      setWorkerLog(JSON.stringify(res, null, 2));
      await loadAll();
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitCS = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.submitCSInquiry({
        market_name: csMarket,
        market_order_id: csOrderId || undefined,
        customer_message: csMessage,
        has_attachment: hasAttachment,
        attachment_description: hasAttachment ? "고객 첨부 파손/변질 사진" : undefined,
        delay_days: Number(delayDays),
      });
      await loadAll();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">
          24시간 자동 발주 워커 · AI CS 관제센터
        </h1>
        <p className="text-sm text-slate-500 mt-1">
          2시간 재고/역마진 동기화 · 10:00/14:00 자동 발주 · 17:00 송장 일괄 발송 및 AI CS 80% 자동 응대 / 텔레그램 에스컬레이션
        </p>
      </div>

      {/* Worker Manual Controls */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-bold text-base text-slate-900">
              스케줄러 파이프라인 수동 실행 (즉시 테스트)
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              백그라운드 APScheduler와 동일한 워커 함수를 즉시 실행하여 결과를 확인합니다.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => triggerWorker("inventory")}
              disabled={busy}
              className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-amber-600 text-white text-xs font-semibold hover:bg-amber-700 disabled:opacity-50"
            >
              <RefreshCw className="w-4 h-4" /> 재고·역마진 동기화 (2h)
            </button>
            <button
              onClick={() => triggerWorker("order")}
              disabled={busy}
              className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-blue-600 text-white text-xs font-semibold hover:bg-blue-700 disabled:opacity-50"
            >
              <PackageCheck className="w-4 h-4" /> 신규 주문 수집·자동 발주 (10/14시)
            </button>
            <button
              onClick={() => triggerWorker("tracking")}
              disabled={busy}
              className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 disabled:opacity-50"
            >
              <Truck className="w-4 h-4" /> 송장 수집·일괄 발송 (17시)
            </button>
          </div>
        </div>

        {workerLog && (
          <pre className="mt-4 p-3.5 rounded-xl bg-slate-950 text-emerald-300 text-[11px] overflow-x-auto max-h-48">
            {workerLog}
          </pre>
        )}
      </div>

      {/* AI CS Agent + Escalation Monitor */}
      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        <form
          onSubmit={handleSubmitCS}
          className="lg:col-span-2 bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-3"
        >
          <div className="flex items-center gap-2 font-bold text-base text-slate-900">
            <Bot className="w-5 h-5 text-blue-600" />
            <span>AI CS 응대 / 에스컬레이션 테스트</span>
          </div>
          <p className="text-xs text-slate-500">
            배송/교환/옵션 문의는 자동 응대하고, 파손 사진·3일 이상 지연·법적 분쟁 키워드 감지 시 텔레그램으로 에스컬레이션합니다.
          </p>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">
                마켓
              </label>
              <select
                value={csMarket}
                onChange={(e) => setCsMarket(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-300 text-xs bg-white"
              >
                <option value="NAVER">스마트스토어</option>
                <option value="COUPANG">쿠팡</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">
                주문번호
              </label>
              <input
                value={csOrderId}
                onChange={(e) => setCsOrderId(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-300 text-xs"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              고객 문의 내용
            </label>
            <textarea
              rows={3}
              value={csMessage}
              onChange={(e) => setCsMessage(e.target.value)}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-xs"
            />
          </div>

          <div className="flex items-center justify-between gap-3 text-xs">
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={hasAttachment}
                onChange={(e) => setHasAttachment(e.target.checked)}
              />
              <span>파손/변질 사진 첨부됨</span>
            </label>
            <div className="flex items-center gap-1.5">
              <span>지연일수:</span>
              <input
                type="number"
                min={0}
                value={delayDays}
                onChange={(e) => setDelayDays(Number(e.target.value))}
                className="w-16 px-2 py-1 rounded-lg border border-slate-300"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={busy}
            className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800"
          >
            <Send className="w-3.5 h-3.5" /> CS 문의 접수 및 AI 판별 실행
          </button>
        </form>

        <div className="lg:col-span-3 bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
          <h2 className="font-bold text-base text-slate-900 mb-3">
            CS 처리 및 에스컬레이션 로그 ({tickets.length}건)
          </h2>
          <div className="space-y-3 max-h-96 overflow-y-auto pr-1">
            {tickets.map((t) => {
              const escalated = t.handling_mode === "ESCALATED";
              return (
                <div
                  key={t.id}
                  className={`p-3.5 rounded-xl border text-xs ${
                    escalated
                      ? "bg-rose-50/70 border-rose-200"
                      : "bg-emerald-50/50 border-emerald-200"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <span className="font-bold inline-flex items-center gap-1.5">
                      {escalated ? (
                        <AlertOctagon className="w-4 h-4 text-rose-600" />
                      ) : (
                        <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                      )}
                      {escalated ? "긴급 에스컬레이션 (자동답변 보류)" : "AI 자동 응대 완료"}
                    </span>
                    <span className="text-[11px] text-slate-500">
                      {t.market_name} · {t.category}
                    </span>
                  </div>
                  <div className="text-slate-800 font-medium">
                    문의: {t.customer_message}
                  </div>
                  {escalated ? (
                    <div className="mt-1.5 text-rose-700 font-semibold">
                      보류 사유: {t.escalation_reason} (텔레그램 알림:{" "}
                      {t.telegram_notified ? "발송됨" : "대기"})
                    </div>
                  ) : (
                    <div className="mt-1.5 text-emerald-800 bg-white/80 p-2 rounded-lg border border-emerald-200">
                      답변: {t.auto_reply_text}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Order Ledger */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 font-bold text-base text-slate-900">
          주문 · 발주 · 송장 원장 ({orders.length}건)
        </div>
        <div className="overflow-x-auto max-h-80 overflow-y-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-200 sticky top-0">
              <tr>
                <th className="px-4 py-2.5">주문번호 / 마켓</th>
                <th className="px-4 py-2.5">상품 / 옵션</th>
                <th className="px-4 py-2.5 text-right">결제금액</th>
                <th className="px-4 py-2.5 text-right">순이익</th>
                <th className="px-4 py-2.5">송장번호</th>
                <th className="px-4 py-2.5 text-center">상태</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {orders.slice(0, 20).map((o) => (
                <tr key={o.id} className="hover:bg-slate-50">
                  <td className="px-4 py-2.5">
                    <div className="font-semibold text-slate-900">
                      {o.market_order_id}
                    </div>
                    <div className="text-[10px] text-slate-400">{o.market_name}</div>
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="font-medium text-slate-800 truncate max-w-xs">
                      {o.product_name}
                    </div>
                    <div className="text-[10px] text-blue-600 font-semibold">
                      {o.option_type === "MAIN" ? "2번 주력 (1+1)" : "1번 미끼 (단품)"} × {o.qty}
                    </div>
                  </td>
                  <td className="px-4 py-2.5 text-right font-medium">
                    {formatKRW(o.sale_amount)}
                  </td>
                  <td className="px-4 py-2.5 text-right font-bold text-emerald-700">
                    {formatKRW(o.net_profit)}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-slate-600">
                    {o.tracking_number || "-"}
                  </td>
                  <td className="px-4 py-2.5 text-center">
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 font-semibold text-[11px]">
                      {o.order_status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
