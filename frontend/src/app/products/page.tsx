"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Calculator,
  CheckCircle2,
  Clock,
  PauseCircle,
  Play,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, formatKRW, ProductItem, SourcingScheduleStatus } from "@/lib/api";

export default function ProductsPage() {
  const [products, setProducts] = useState<ProductItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [keyword, setKeyword] = useState("");
  const [scheduleStatus, setScheduleStatus] = useState<SourcingScheduleStatus | null>(null);
  const [sourcingResult, setSourcingResult] = useState<any>(null);
  const [runningSourcing, setRunningSourcing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [catalogs, setCatalogs] = useState<
    Array<{ supplier_name: string; item_count: number; updated_at: string | null }>
  >([]);
  const [catalogSupplier, setCatalogSupplier] = useState("도매토피아");
  const [uploadingCatalog, setUploadingCatalog] = useState(false);
  const [catalogNotice, setCatalogNotice] = useState<string | null>(null);

  // Real-time Dynamic Pricing Simulator state
  const [supplyPrice, setSupplyPrice] = useState(11500);
  const [shippingFee, setShippingFee] = useState(3000);
  const [targetMargin, setTargetMargin] = useState(10);
  const [taxType, setTaxType] = useState<"GENERAL" | "SIMPLIFIED">("GENERAL");
  const [simResult, setSimResult] = useState<any>(null);

  const loadScheduleStatus = useCallback(async () => {
    try {
      const status = await api.getSourcingScheduleStatus();
      setScheduleStatus(status);
      const displayKeywords =
        status.recommended_keywords?.length > 0
          ? status.recommended_keywords
          : status.searched_keywords || [];
      if (displayKeywords.length > 0) {
        setKeyword(displayKeywords.join(", "));
      }
    } catch {
      // ignore if backend not ready
    }
  }, []);

  const loadProducts = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.getProducts();
      setProducts(list);
    } finally {
      setLoading(false);
    }
  }, []);

  const loadCatalogs = useCallback(async () => {
    try {
      const res = await api.getSupplierCatalogSummary();
      setCatalogs(res.catalogs || []);
    } catch {
      // ignore if offline
    }
  }, []);

  useEffect(() => {
    loadProducts();
    loadScheduleStatus();
    loadCatalogs();
  }, [loadProducts, loadScheduleStatus, loadCatalogs]);

  const handleUploadCatalogFile = async (file: File | null) => {
    if (!file) return;
    setUploadingCatalog(true);
    setActionError(null);
    setCatalogNotice(null);
    try {
      const base64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("파일 읽기에 실패했습니다."));
        reader.readAsDataURL(file);
      });
      const res = await api.uploadSupplierCatalog({
        supplier_name: catalogSupplier,
        filename: file.name,
        content_base64: base64,
      });
      setCatalogNotice(
        `[${res.supplier_name}] 신규 ${res.imported_count}건 · 갱신 ${res.updated_count}건 등록 완료 (총 ${res.total_catalog_count}건 자동 소싱 대기 중)`
      );
      await loadCatalogs();
    } catch (err: any) {
      setActionError(err?.message || "도매처 엑셀 업로드 중 오류가 발생했습니다.");
    } finally {
      setUploadingCatalog(false);
    }
  };

  const handleRunSourcing = async (overrideKeywords?: string[], autoSelect = false) => {
    setRunningSourcing(true);
    setActionError(null);
    try {
      const parsed = overrideKeywords
        ? overrideKeywords
        : keyword
            .split(",")
            .map((k) => k.trim())
            .filter(Boolean);
      const res = await api.runSourcing(parsed, taxType, autoSelect || parsed.length === 0);
      setSourcingResult(res);
      if (res.keywords?.length) {
        setKeyword(res.keywords.join(", "));
      }
      await Promise.all([loadProducts(), loadScheduleStatus()]);
    } catch (err: any) {
      setActionError(err?.message || "소싱 실행 중 오류가 발생했습니다.");
    } finally {
      setRunningSourcing(false);
    }
  };

  const handleRunMidnightNow = async () => {
    setRunningSourcing(true);
    setActionError(null);
    try {
      const res = await api.runMidnightSourcingNow();
      if (res.sourcing) {
        setSourcingResult(res.sourcing);
        if (res.sourcing.keywords?.length) {
          setKeyword(res.sourcing.keywords.join(", "));
        }
      }
      await Promise.all([loadProducts(), loadScheduleStatus()]);
    } catch (err: any) {
      setActionError(err?.message || "자정 자동 사이클 실행 중 오류가 발생했습니다.");
    } finally {
      setRunningSourcing(false);
    }
  };

  const handleSimulate = async () => {
    setActionError(null);
    try {
      const res = await api.simulatePricing({
        supply_price: Number(supplyPrice),
        supply_shipping_fee: Number(shippingFee),
        target_margin_rate: Number(targetMargin),
        tax_type: taxType,
      });
      setSimResult(res);
    } catch (err: any) {
      setActionError(err?.message || "마진 시뮬레이션 오류");
    }
  };

  const handleStatusChange = async (
    productId: string,
    status: "ACTIVE" | "HALTED" | "PENDING"
  ) => {
    setActionError(null);
    try {
      await api.updateProductStatus(productId, status);
      await loadProducts();
    } catch (err: any) {
      setActionError(err?.message || "상품 상태 변경 오류");
    }
  };

  const handleDeleteProduct = async (product: ProductItem) => {
    setActionError(null);
    try {
      await api.deleteProduct(product.id);
      await loadProducts();
    } catch (err: any) {
      setActionError(err?.message || "상품 삭제 오류");
    }
  };

  const handleCleanupNonActive = async () => {
    setActionError(null);
    try {
      await api.cleanupNonActiveProducts();
      await loadProducts();
    } catch (err: any) {
      setActionError(err?.message || "비활성 상품 정리 오류");
    }
  };

  const handleSimulateCostSpike = async (p: ProductItem) => {
    setActionError(null);
    try {
      const spikedCost = Math.round(p.supply_price * 1.25);
      await api.repriceProduct(p.id, spikedCost, p.supply_shipping_fee);
      await loadProducts();
    } catch (err: any) {
      setActionError(err?.message || "원가 급등 시뮬레이션 오류");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">
            트렌드 소싱 · 다이나믹 프라이싱 · 승인 관리
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            블루오션(&lt;10곳) · 시중가 82%↓(바가지 차단) · 순마진 10%↑(수수료·배송비 제외) · 재고 50↑ · KC인증 · 매일 KST 00:00 자동 갱신
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 sm:flex-initial">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="조건 부합 자동 검색 키워드"
              className="pl-9 pr-3 py-2 rounded-xl border border-slate-300 bg-white text-sm w-full sm:w-72 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>
          <button
            onClick={() => handleRunSourcing()}
            disabled={runningSourcing}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-blue-600 text-white text-sm font-semibold hover:bg-blue-700 disabled:opacity-50 shadow-sm"
          >
            <RefreshCw className={`w-4 h-4 ${runningSourcing ? "animate-spin" : ""}`} />
            <span>{runningSourcing ? "소싱 분석 중..." : "소싱 엔진 실행"}</span>
          </button>
        </div>
      </div>

      {actionError && (
        <div className="bg-amber-50 border border-amber-300 text-amber-900 rounded-2xl p-4 flex items-start justify-between gap-3 text-sm">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
            <div>
              <div className="font-bold">실행 안내</div>
              <div className="text-xs text-amber-800 mt-0.5 leading-relaxed">{actionError}</div>
            </div>
          </div>
          <button
            onClick={() => setActionError(null)}
            className="text-xs font-bold text-amber-700 hover:text-amber-950 shrink-0"
          >
            닫기
          </button>
        </div>
      )}

      {/* Automated KST 00:00 Criteria-Keyword Schedule Banner */}
      {scheduleStatus && (
        <div className="bg-gradient-to-r from-slate-900 via-slate-800 to-blue-950 text-white rounded-2xl p-4 shadow-sm space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold ${
                  scheduleStatus.schedule_active
                    ? "bg-emerald-500/20 text-emerald-300 border border-emerald-400/30"
                    : "bg-amber-500/20 text-amber-300 border border-amber-400/30"
                }`}
              >
                <Clock className="w-3.5 h-3.5" />
                {scheduleStatus.schedule_active
                  ? `${scheduleStatus.cron_label} 자동 실행 활성`
                  : "스케줄러 대기 중"}
              </span>
              {scheduleStatus.catchup_guard_active && (
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-bold bg-sky-500/20 text-sky-200 border border-sky-400/30">
                  PC 종료·절전 시 자동 보충(Catch-up) 활성
                </span>
              )}
              <span className="text-xs text-slate-300">
                다음 자동 실행: <strong className="text-white">{scheduleStatus.next_run_kst}</strong>
              </span>
              {scheduleStatus.last_run_kst && (
                <span className="text-xs text-slate-400">
                  · 마지막 실행: {scheduleStatus.last_run_kst}
                  {scheduleStatus.last_summary
                    ? ` (스캔 ${scheduleStatus.last_summary.total_scanned} / 통과 ${scheduleStatus.last_summary.approved_count} / 폐기 ${scheduleStatus.last_summary.rejected_count})`
                    : ""}
                </span>
              )}
            </div>

            <button
              onClick={handleRunMidnightNow}
              disabled={runningSourcing}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 border border-white/20 text-xs font-semibold text-white disabled:opacity-50"
            >
              <Sparkles className="w-3.5 h-3.5 text-sky-300" />
              <span>자정 자동 사이클 지금 실행</span>
            </button>
          </div>

          <div className="space-y-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-slate-300 font-semibold">
                {scheduleStatus.keyword_source === "NAVER_DATALAB_LIVE"
                  ? `네이버 데이터랩 실시간 인기키워드 (${
                      scheduleStatus.recommended_keywords?.length || 0
                    }개):`
                  : "조건 부합 자동 검색 키워드:"}
              </span>
              {scheduleStatus.keyword_source === "NAVER_DATALAB_LIVE" && (
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/30">
                  NAVER DataLab LIVE
                  {scheduleStatus.datalab_date_range ? ` · ${scheduleStatus.datalab_date_range}` : ""}
                </span>
              )}
            </div>

            {scheduleStatus.keyword_categories &&
            Object.keys(scheduleStatus.keyword_categories).length > 0 ? (
              <div className="space-y-1.5">
                {Object.entries(scheduleStatus.keyword_categories).map(([cat, kws]) => (
                  <div key={cat} className="flex flex-wrap items-center gap-1.5">
                    <span className="px-2 py-0.5 rounded-md bg-white/10 text-slate-300 text-[11px] font-bold shrink-0">
                      {cat}
                    </span>
                    {(kws || []).map((kw) => (
                      <button
                        key={`${cat}-${kw}`}
                        onClick={() => handleRunSourcing([kw], false)}
                        disabled={runningSourcing}
                        className="px-2.5 py-0.5 rounded-full bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/30 text-sky-200 font-semibold transition-colors"
                        title="클릭하여 이 키워드로 즉시 소싱 실행"
                      >
                        #{kw}
                      </button>
                    ))}
                  </div>
                ))}
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-1.5">
                {(scheduleStatus.recommended_keywords?.length
                  ? scheduleStatus.recommended_keywords
                  : scheduleStatus.searched_keywords
                ).map((kw) => (
                  <button
                    key={kw}
                    onClick={() => handleRunSourcing([kw], false)}
                    disabled={runningSourcing}
                    className="px-2.5 py-1 rounded-full bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/30 text-sky-200 font-semibold transition-colors"
                    title="클릭하여 이 키워드로 즉시 소싱 실행"
                  >
                    #{kw}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Multi-Supplier Catalog Auto-Sourcing Panel (Onchannel / Dometopia / Domesin) */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-bold text-slate-900">
              연동 도매처 · 상품DB 자동 소싱 관리
            </div>
            <p className="text-xs text-slate-500 mt-0.5">
              도매매·오너클랜(실시간 API)과 함께, 온채널·도매토피아 상품 엑셀을 1회 등록해 두면 매일 자정·수동 소싱 시 네이버 데이터랩 키워드로 자동 동시 탐색합니다.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={catalogSupplier}
              onChange={(e) => setCatalogSupplier(e.target.value)}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700"
            >
              <option value="도매토피아">도매토피아</option>
              <option value="온채널">온채널</option>
              <option value="도매의신">도매의신</option>
              <option value="기타도매처">기타 도매처</option>
            </select>
            <label
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                uploadingCatalog
                  ? "bg-slate-200 text-slate-500"
                  : "bg-indigo-600 text-white hover:bg-indigo-700"
              }`}
            >
              <span>{uploadingCatalog ? "엑셀 등록 중..." : "엑셀/CSV 상품DB 업로드"}</span>
              <input
                type="file"
                accept=".xlsx,.xls,.csv"
                disabled={uploadingCatalog}
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  handleUploadCatalogFile(f);
                  e.currentTarget.value = "";
                }}
              />
            </label>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="px-2.5 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-700 font-semibold">
            도매매 · 실시간 API 연결됨
          </span>
          <span className="px-2.5 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-700 font-semibold">
            오너클랜 · 실시간 API 연결됨
          </span>
          {catalogs.map((c) => (
            <span
              key={c.supplier_name}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-indigo-50 border border-indigo-200 text-indigo-700 font-semibold"
            >
              <span>
                {c.supplier_name} · 상품DB {c.item_count.toLocaleString()}건 자동 소싱 활성
              </span>
              <button
                onClick={async () => {
                  try {
                    await api.clearSupplierCatalog(c.supplier_name);
                    await loadCatalogs();
                  } catch (err: any) {
                    setActionError(err?.message || "카탈로그 초기화 오류");
                  }
                }}
                className="text-indigo-400 hover:text-rose-600 font-bold"
                title="이 도매처 카탈로그 비우기"
              >
                ×
              </button>
            </span>
          ))}
        </div>
        {catalogNotice && (
          <div className="text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2">
            {catalogNotice}
          </div>
        )}
      </div>

      {/* Sourcing Audit Summary */}
      {sourcingResult && (
        <div className="bg-white rounded-2xl border border-blue-200 p-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <div className="font-bold text-sm text-slate-900">
              소싱 스캔 결과: 총 {sourcingResult.total_scanned}건 중{" "}
              <span className="text-emerald-600">합격 {sourcingResult.approved_count}건</span> ·{" "}
              <span className="text-rose-600">자동 폐기 {sourcingResult.rejected_count}건</span>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
            {sourcingResult.rejected.map((r: any, i: number) => (
              <div
                key={i}
                className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs"
              >
                <div className="font-semibold text-rose-900 truncate">
                  [폐기] {r.candidate.raw_name}
                </div>
                <div className="text-rose-700 mt-1">
                  사유: {r.reject_reasons.join(" / ")}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Dynamic Pricing & Option Structuring Simulator */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
        <div className="flex items-center gap-2 mb-4">
          <Calculator className="w-5 h-5 text-blue-600" />
          <h2 className="font-bold text-base text-slate-900">
            미끼(단품) + 주력(1+1 합배송) 프라이싱 시뮬레이터
          </h2>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 items-end">
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              공급가 (VAT포함)
            </label>
            <input
              type="number"
              value={supplyPrice}
              onChange={(e) => setSupplyPrice(Number(e.target.value))}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              공급처 배송비
            </label>
            <input
              type="number"
              value={shippingFee}
              onChange={(e) => setShippingFee(Number(e.target.value))}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              목표 순마진율 (%)
            </label>
            <input
              type="number"
              value={targetMargin}
              onChange={(e) => setTargetMargin(Number(e.target.value))}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              과세 유형
            </label>
            <select
              value={taxType}
              onChange={(e) => setTaxType(e.target.value as any)}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm bg-white"
            >
              <option value="GENERAL">일반과세자 (10% 차액)</option>
              <option value="SIMPLIFIED">간이과세자 (1.5%)</option>
            </select>
          </div>
          <button
            onClick={handleSimulate}
            className="px-4 py-2 rounded-xl bg-slate-900 text-white text-sm font-semibold hover:bg-slate-800"
          >
            옵션가 자동 산출
          </button>
        </div>

        {simResult && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-4">
            {(["NAVER", "COUPANG"] as const).map((ch) => {
              const plan = simResult.channels[ch];
              return (
                <div
                  key={ch}
                  className="p-4 rounded-xl border border-slate-200 bg-slate-50 text-xs space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-sm text-slate-900">
                      {ch === "NAVER" ? "네이버 스마트스토어 (5.8%)" : "쿠팡 (10.8%)"}
                    </span>
                    <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-semibold">
                      무료배송 포함
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-3 pt-1">
                    <div className="p-3 rounded-lg bg-white border border-slate-200">
                      <div className="text-slate-500">1번 미끼 옵션 (단품)</div>
                      <div className="text-base font-extrabold text-slate-900 mt-0.5">
                        {formatKRW(plan.hook_option.sale_price)}
                      </div>
                      <div className="text-emerald-700 font-semibold mt-1">
                        순이익 {formatKRW(plan.hook_option.net_profit)} ({plan.hook_option.net_margin_rate}%)
                      </div>
                      <div className="text-slate-400">
                        수수료 {formatKRW(plan.hook_option.market_fee)} · VAT {formatKRW(plan.hook_option.vat_difference)}
                      </div>
                    </div>
                    <div className="p-3 rounded-lg bg-blue-50/70 border border-blue-200">
                      <div className="text-blue-700 font-semibold">
                        2번 주력 옵션 (1+1 합배송)
                      </div>
                      <div className="text-base font-extrabold text-blue-950 mt-0.5">
                        {formatKRW(plan.main_option.sale_price)}
                      </div>
                      <div className="text-emerald-700 font-semibold mt-1">
                        순이익 {formatKRW(plan.main_option.net_profit)} ({plan.main_option.net_margin_rate}%)
                      </div>
                      <div className="text-blue-600">
                        고객 할인 {formatKRW(plan.customer_bundle_discount)} / 셀러 보너스 {formatKRW(plan.seller_shipping_bonus)}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Master Product Table */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="font-bold text-base text-slate-900">
              마스터 상품 목록 ({products.length}건)
            </h2>
            <span className="text-xs text-slate-500">
              매일 자정(00:00) 소싱 전 판매중(ACTIVE) 외 목록은 자동 삭제됩니다
            </span>
          </div>
          <button
            onClick={handleCleanupNonActive}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 text-xs font-semibold hover:bg-rose-100"
          >
            <Trash2 className="w-3.5 h-3.5" />
            <span>판매중 외 목록 즉시 정리</span>
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
              <tr>
                <th className="px-4 py-3 font-semibold">상품명 / 공급처</th>
                <th className="px-4 py-3 font-semibold text-right">공급가+배송</th>
                <th className="px-4 py-3 font-semibold text-right">1번 미끼가</th>
                <th className="px-4 py-3 font-semibold text-right">2번 주력(1+1)</th>
                <th className="px-4 py-3 font-semibold text-right">예상 마진</th>
                <th className="px-4 py-3 font-semibold text-right">재고</th>
                <th className="px-4 py-3 font-semibold text-center">상태</th>
                <th className="px-4 py-3 font-semibold text-right">운영 제어</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading ? (
                <tr>
                  <td colSpan={8} className="py-10 text-center text-slate-400">
                    상품 목록을 불러오는 중...
                  </td>
                </tr>
              ) : (
                products.map((p) => {
                  const lowMargin = p.expected_margin_rate < 5;
                  const lowStock = p.stock_qty < 5;
                  const specsObj = (p.specs || {}) as Record<string, any>;
                  const sellerCount =
                    typeof specsObj["시중판매처수"] === "number"
                      ? specsObj["시중판매처수"]
                      : null;
                  const marketBenchmark =
                    typeof specsObj["시중기준가"] === "number"
                      ? specsObj["시중기준가"]
                      : null;
                  const naverProductNo = specsObj["스마트스토어원상품번호"];
                  return (
                    <tr key={p.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3 max-w-xs">
                        <div className="font-semibold text-slate-900 truncate">
                          {p.product_name}
                        </div>
                        <div className="text-[11px] text-slate-400 mt-0.5">
                          {p.supplier_name} ({p.supplier_product_code}) · {p.category}
                          {p.kc_cert_number ? ` · KC: ${p.kc_cert_number}` : ""}
                        </div>
                        {(naverProductNo || sellerCount !== null || marketBenchmark !== null) && (
                          <div className="flex flex-wrap items-center gap-1.5 mt-1">
                            {naverProductNo && (
                              <span className="px-1.5 py-0.5 rounded bg-[#03C75A]/15 text-[#029945] border border-[#03C75A]/30 text-[10px] font-bold">
                                스마트스토어 판매중 (#{naverProductNo})
                              </span>
                            )}
                            {sellerCount !== null && (
                              <span
                                className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                                  sellerCount < 10
                                    ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                                    : "bg-rose-50 text-rose-700 border border-rose-200"
                                }`}
                              >
                                시중 판매처 {sellerCount.toLocaleString()}곳
                              </span>
                            )}
                            {marketBenchmark !== null && (
                              <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-semibold">
                                시중 기준가 {formatKRW(marketBenchmark)}
                              </span>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right text-slate-700">
                        {formatKRW(p.supply_price)}
                        <div className="text-[10px] text-slate-400">
                          +{formatKRW(p.supply_shipping_fee)}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right font-semibold text-slate-900">
                        {formatKRW(p.hook_option_price)}
                      </td>
                      <td className="px-4 py-3 text-right font-semibold text-blue-700">
                        {formatKRW(p.main_option_price)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <span
                          className={`inline-flex items-center gap-1 font-bold ${
                            lowMargin ? "text-rose-600" : "text-emerald-600"
                          }`}
                        >
                          {lowMargin && <AlertTriangle className="w-3.5 h-3.5" />}
                          {p.expected_margin_rate.toFixed(1)}%
                        </span>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <span
                          className={`font-bold ${
                            lowStock ? "text-rose-600" : "text-slate-800"
                          }`}
                        >
                          {p.stock_qty}개
                        </span>
                      </td>
                      <td className="px-4 py-3 text-center">
                        <StatusBadge status={p.status} />
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          {p.status !== "ACTIVE" && (
                            <button
                              onClick={() => handleStatusChange(p.id, "ACTIVE")}
                              className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700 inline-flex items-center gap-1"
                            >
                              <Play className="w-3 h-3" /> 승인
                            </button>
                          )}
                          {p.status === "ACTIVE" && (
                            <button
                              onClick={() => handleStatusChange(p.id, "HALTED")}
                              className="px-2.5 py-1 rounded-lg bg-slate-200 text-slate-700 font-semibold hover:bg-slate-300 inline-flex items-center gap-1"
                            >
                              <PauseCircle className="w-3 h-3" /> 중지
                            </button>
                          )}
                          <button
                            onClick={() => handleSimulateCostSpike(p)}
                            title="공급가 25% 인상 시뮬레이션 (역마진 방어 락 테스트)"
                            className="px-2.5 py-1 rounded-lg bg-amber-100 text-amber-800 font-semibold hover:bg-amber-200 inline-flex items-center gap-1"
                          >
                            <ShieldAlert className="w-3 h-3" /> 원가급등 테스트
                          </button>
                          <button
                            onClick={() => handleDeleteProduct(p)}
                            title="목록에서 삭제"
                            className="p-1.5 rounded-lg bg-rose-50 text-rose-600 hover:bg-rose-100 inline-flex items-center"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function StatusBadge({ status }: { status: ProductItem["status"] }) {
  const styles: Record<ProductItem["status"], string> = {
    ACTIVE: "bg-emerald-100 text-emerald-800",
    PENDING: "bg-amber-100 text-amber-800",
    OUT_OF_STOCK: "bg-slate-200 text-slate-700",
    HALTED: "bg-rose-100 text-rose-800",
  };
  const labels: Record<ProductItem["status"], string> = {
    ACTIVE: "판매중",
    PENDING: "승인대기",
    OUT_OF_STOCK: "일시품절",
    HALTED: "판매중지",
  };
  return (
    <span className={`px-2.5 py-1 rounded-full text-[11px] font-bold ${styles[status]}`}>
      {labels[status]}
    </span>
  );
}
