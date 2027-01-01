// Supports 3 modes seamlessly:
// 1. Local / Vercel / Docker: same-origin Next.js /api/* proxy to FastAPI
// 2. GitHub Pages + Live Server URL (saved in localStorage): live API calls
// 3. GitHub Pages Standalone (PC off / mobile): baked snapshot.json fallback (zero errors!)
export const BASE_PATH = (process.env.NEXT_PUBLIC_BASE_PATH || "").replace(/\/$/, "");
export const IS_STATIC_MODE = process.env.NEXT_PUBLIC_STATIC_MODE === "true";
export const LIVE_API_STORAGE_KEY = "ruahpick_live_api_url";
export const STATIC_AUTH_STORAGE_KEY = "ruahpick_static_auth_v1";
// SHA-256 of dashboard passcode (no plaintext secret in git)
export const STATIC_AUTH_HASH =
  "603c14500dd4bb4f6624257ddda93d315fae4e786a65628e8d8087c6e872db4c";

const ENV_API_BASE = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");
const LOCAL_PC_BACKEND = "http://127.0.0.1:8000";

let autoLocalProbePromise: Promise<string | null> | null = null;
let autoLocalBackendUrl: string | null = null;

export function getLiveApiBase(): string {
  if (typeof window !== "undefined") {
    const custom = (window.localStorage.getItem(LIVE_API_STORAGE_KEY) || "").trim();
    if (custom) return custom.replace(/\/$/, "");
  }
  return ENV_API_BASE;
}

export function setLiveApiBase(url: string): void {
  if (typeof window === "undefined") return;
  const cleaned = url.trim().replace(/\/$/, "");
  if (cleaned) {
    window.localStorage.setItem(LIVE_API_STORAGE_KEY, cleaned);
  } else {
    window.localStorage.removeItem(LIVE_API_STORAGE_KEY);
  }
  autoLocalProbePromise = null;
  autoLocalBackendUrl = null;
}

async function probeLocalPcBackend(forceRetry = false): Promise<string | null> {
  if (typeof window === "undefined" || !IS_STATIC_MODE) return null;
  if (getLiveApiBase()) return getLiveApiBase();
  // Never permanently cache a failed (null) probe so restarting the PC backend reconnects automatically
  if (forceRetry || (!autoLocalBackendUrl && autoLocalProbePromise)) {
    autoLocalProbePromise = null;
  }
  if (!autoLocalProbePromise) {
    autoLocalProbePromise = (async () => {
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 1500);
      try {
        const res = await fetch(`${LOCAL_PC_BACKEND}/health`, {
          method: "GET",
          mode: "cors",
          cache: "no-store",
          signal: controller.signal,
        });
        if (res.ok) {
          autoLocalBackendUrl = LOCAL_PC_BACKEND;
          return LOCAL_PC_BACKEND;
        }
      } catch {
        // Not on user's PC or local backend is off -> snapshot mode
      } finally {
        window.clearTimeout(timer);
      }
      autoLocalBackendUrl = null;
      autoLocalProbePromise = null;
      return null;
    })();
  }
  return autoLocalProbePromise;
}

export async function detectLiveConnectionMode(): Promise<
  "CUSTOM_LIVE" | "LOCAL_PC_LIVE" | "SNAPSHOT"
> {
  if (!IS_STATIC_MODE) return "CUSTOM_LIVE";
  if (getLiveApiBase()) return "CUSTOM_LIVE";
  const local = await probeLocalPcBackend();
  return local ? "LOCAL_PC_LIVE" : "SNAPSHOT";
}

async function resolveActiveApiBase(): Promise<string> {
  const explicit = getLiveApiBase();
  if (explicit) return explicit;
  if (!IS_STATIC_MODE) return "";
  const local = await probeLocalPcBackend();
  return local || "";
}

export const API_BASE = ENV_API_BASE;

export function prefixAssetPath(url: string, liveBase?: string): string {
  if (!url) return url;
  if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("data:")) {
    return url;
  }
  const cleanLive = (liveBase || "").replace(/\/+$/, "");
  if (cleanLive && (url.startsWith("/generated/") || url.startsWith("/products/"))) {
    return `${cleanLive}${url}`;
  }
  if (!BASE_PATH) return url;
  if (url.startsWith(`${BASE_PATH}/`)) return url;
  if (
    url.startsWith("/generated/") ||
    url.startsWith("/pages-media/") ||
    url.startsWith("/products/")
  ) {
    return `${BASE_PATH}${url}`;
  }
  return url;
}

function rewriteDetailHtmlAssets(html: string, liveBase?: string): string {
  if (!html) return html;
  const cleanLive = (liveBase || "").replace(/\/+$/, "");
  let out = html;
  if (cleanLive) {
    out = out
      .replaceAll('src="/generated/', `src="${cleanLive}/generated/`)
      .replaceAll("src='/generated/", `src='${cleanLive}/generated/`)
      .replaceAll('src="/products/', `src="${cleanLive}/products/`)
      .replaceAll("src='/products/", `src='${cleanLive}/products/`);
  } else if (BASE_PATH) {
    out = out
      .replaceAll('src="/generated/', `src="${BASE_PATH}/generated/`)
      .replaceAll("src='/generated/", `src='${BASE_PATH}/generated/`)
      .replaceAll('src="/products/', `src="${BASE_PATH}/products/`)
      .replaceAll("src='/products/", `src='${BASE_PATH}/products/`);
  }
  if (BASE_PATH) {
    out = out
      .replaceAll('src="/pages-media/', `src="${BASE_PATH}/pages-media/`)
      .replaceAll("src='/pages-media/", `src='${BASE_PATH}/pages-media/`);
  }
  return out;
}

function rewriteContentAssets<T extends Record<string, any>>(content: T, liveBase?: string): T {
  if (!content) return content;
  if (!BASE_PATH && !liveBase) return content;
  const cloned: Record<string, any> = {
    ...content,
    ...(typeof content.detail_html === "string"
      ? { detail_html: rewriteDetailHtmlAssets(content.detail_html, liveBase) }
      : {}),
    ...(typeof content.image_url === "string"
      ? { image_url: prefixAssetPath(content.image_url, liveBase) }
      : {}),
  };
  if (cloned.builder_state?.sections) {
    const nextSections: Record<string, any> = {};
    for (const [k, sec] of Object.entries(cloned.builder_state.sections)) {
      nextSections[k] = {
        ...(sec as any),
        generatedImage: prefixAssetPath((sec as any)?.generatedImage || "", liveBase),
      };
    }
    cloned.builder_state = {
      ...cloned.builder_state,
      cutout_image: prefixAssetPath(cloned.builder_state.cutout_image || "", liveBase),
      ...(cloned.builder_state.top_shortform
        ? {
            top_shortform: {
              ...cloned.builder_state.top_shortform,
              gif_url: prefixAssetPath(cloned.builder_state.top_shortform.gif_url || "", liveBase),
              video_url: prefixAssetPath(cloned.builder_state.top_shortform.video_url || "", liveBase),
              first_frame_url: prefixAssetPath(
                cloned.builder_state.top_shortform.first_frame_url || "",
                liveBase
              ),
              ...(Array.isArray(cloned.builder_state.top_shortform.raw_clip_urls)
                ? {
                    raw_clip_urls: cloned.builder_state.top_shortform.raw_clip_urls.map((u: string) =>
                      prefixAssetPath(u || "", liveBase)
                    ),
                  }
                : {}),
            },
          }
        : {}),
      sections: nextSections,
    };
  }
  return cloned as T;
}

export interface DashboardKPI {
  total_revenue: number;
  total_cost: number;
  total_market_fee: number;
  total_ad_spend: number;
  real_net_profit: number;
  net_margin_rate: number;
  order_count: number;
}

export interface AlertItem {
  id: string;
  alert_type: string;
  severity: string;
  product_id: string | null;
  title: string;
  message: string;
  telegram_sent: boolean;
  created_at: string | null;
}

export interface RiskProduct {
  id: string;
  product_name: string;
  supplier_name: string;
  stock_qty: number;
  expected_margin_rate: number;
  status: string;
}

export interface DashboardSummary {
  period: "daily" | "weekly" | "monthly";
  kpi: DashboardKPI;
  product_counts: {
    total: number;
    active: number;
    pending: number;
    out_of_stock: number;
    halted: number;
  };
  urgent_cs_count: number;
  market_comparison: Record<
    string,
    { orders: number; revenue: number; market_fee: number; net_profit: number }
  >;
  daily_trend: Array<{
    date: string;
    revenue: number;
    net_profit: number;
    orders: number;
  }>;
  settlement_calendar: Array<{
    date: string;
    naver_amount: number;
    coupang_amount: number;
    total_amount: number;
  }>;
  alerts: AlertItem[];
  risk_products: RiskProduct[];
}

export interface SourcingScheduleStatus {
  schedule_active: boolean;
  catchup_guard_active?: boolean;
  cron_label: string;
  next_run_kst: string;
  last_run_kst: string | null;
  last_auto_cycle_date_kst?: string | null;
  last_trigger_type: string | null;
  searched_keywords: string[];
  recommended_keywords: string[];
  keyword_source?: string;
  keyword_categories?: Record<string, string[]>;
  datalab_date_range?: string | null;
  approved_keywords: string[];
  last_summary: {
    total_scanned: number;
    approved_count: number;
    rejected_count: number;
    expired_count: number;
  } | null;
  criteria: string[];
}

export interface ProductItem {
  id: string;
  supplier_name: string;
  supplier_product_code: string;
  product_name: string;
  category: string;
  supply_price: number;
  supply_shipping_fee: number;
  hook_option_price: number;
  main_option_price: number;
  expected_margin_rate: number;
  stock_qty: number;
  kc_cert_number: string | null;
  channel_prices: Record<string, any>;
  specs: Record<string, any>;
  image_urls: string[];
  status: "PENDING" | "ACTIVE" | "OUT_OF_STOCK" | "HALTED";
  has_content: boolean;
  updated_at: string | null;
}

export interface BuilderSectionMeta {
  num: string;
  name: string;
  needsImage: boolean;
  defaultRatio: string;
  photoRole: string;
}

export interface ApprovalJobItem {
  id: string;
  product_id: string | null;
  product_name: string;
  supplier_name: string;
  supplier_product_code: string;
  queue_position: number;
  wait_order: number | null;
  status:
    | "QUEUED"
    | "DETAIL_GENERATING"
    | "SHORTFORM_GENERATING"
    | "DETAIL_EMBEDDING"
    | "PUBLISHING"
    | "COMPLETED"
    | "FAILED_HOLD";
  current_step: string;
  progress_pct: number;
  shortform_status: "PENDING" | "GENERATING" | "COMPLETED" | "FAILED";
  shortform_video_url: string | null;
  shortform_gif_url: string | null;
  shortform_cdn_url: string | null;
  shortform_engine: string | null;
  shortform_drama_scenario: {
    drama_title?: string;
    curiosity_line?: string;
    hook_0_3s?: string;
    body_3_12s?: string;
    cta_12_15s?: string;
    scenes?: Array<{
      scene_no: number;
      time_range: string;
      korean_subtitle: string;
      narration: string;
    }>;
  } | null;
  naver_origin_product_no: string | null;
  naver_category_id: string | null;
  naver_category_name: string | null;
  failure_stage: string | null;
  failure_reason: string | null;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string | null;
}

export interface ApprovalQueueSnapshot {
  is_busy: boolean;
  processing: ApprovalJobItem | null;
  waiting: ApprovalJobItem[];
  waiting_count: number;
  held_failed: ApprovalJobItem[];
  completed: ApprovalJobItem[];
  by_product_id: Record<string, ApprovalJobItem>;
}

export interface BuilderState {
  version: string;
  tone: "brand" | "premium" | "deal";
  seo_title: string;
  hero_source_image?: string;
  cutout_image?: string;
  top_shortform?: {
    status?: "COMPLETED" | "FAILED" | "PENDING" | "GENERATING";
    failure_reason?: string | null;
    drama_title?: string;
    curiosity_line?: string;
    scenario_summary?: string;
    store_cta_text?: string;
    bgm_mood?: "warm_drama" | "cozy_lofi" | "bright_daily";
    agent_logs?: Array<{
      agent: string;
      status: string;
      score?: number;
      revised?: boolean;
      note: string;
    }>;
    gif_url?: string;
    video_url?: string;
    video_local_path?: string;
    first_frame_url?: string;
    cdn_url?: string;
    raw_clip_urls?: string[];
    has_saved_raw_clips?: boolean;
    engine?: string;
    duration_seconds?: number;
    scenes?: Array<{
      scene_no?: number;
      act?: number;
      time_range?: string;
      speaker?: string;
      dialogue?: string;
      korean_subtitle?: string;
      narration?: string;
      visual_prompt_en?: string;
    }>;
  };
  insight: {
    sourceCount: number;
    certTitle: string;
    certBody: string;
    keywords: string[];
    sources: Array<{ title: string; url: string }>;
    engineMode?: string;
  };
  sectionOrder: string[];
  sections: Record<string, any>;
}

export interface ShortformReviewItem {
  product_id: string;
  product_name: string;
  supplier_product_code?: string;
  status: string;
  failure_reason?: string | null;
  drama_title: string;
  curiosity_line?: string;
  scenario_summary?: string;
  store_cta_text?: string;
  bgm_mood?: "warm_drama" | "cozy_lofi" | "bright_daily";
  video_url: string;
  video_local_path?: string;
  gif_url?: string;
  cdn_url?: string;
  first_frame_url?: string;
  engine?: string;
  duration_seconds?: number;
  has_saved_raw_clips?: boolean;
  raw_clip_urls?: string[];
  smartstore_registered?: boolean;
}

export interface ProductContentData {
  product_id: string;
  seo_title: string;
  detail_html: string;
  builder_state?: BuilderState;
  section_meta?: Record<string, BuilderSectionMeta>;
  aspect_specs?: Record<string, { w: number; h: number; label: string }>;
  shortform_script: {
    duration_seconds: number;
    hook_0_3s: string;
    body_3_12s: string;
    cta_12_15s: string;
    visual_cues: string[];
    hashtags: string[];
  };
  card_news: Array<{
    slide_no: number;
    headline: string;
    body: string;
  }>;
  webhook_sent_at: string | null;
}

export interface OrderRecord {
  id: string;
  market_name: string;
  market_order_id: string;
  product_id: string;
  product_name: string;
  option_type: string;
  qty: number;
  sale_amount: number;
  cost_amount: number;
  market_fee: number;
  net_profit: number;
  tracking_number: string | null;
  order_status: string;
  created_at: string | null;
}

export interface CSTicketRecord {
  id: string;
  market_name: string;
  market_order_id: string | null;
  customer_message: string;
  has_attachment: boolean;
  delay_days: number;
  category: string;
  handling_mode: "AUTO_REPLIED" | "ESCALATED";
  auto_reply_text: string | null;
  escalation_reason: string | null;
  telegram_notified: boolean;
  status: string;
  created_at: string | null;
}

interface StaticSnapshotData {
  exported_at_kst: string;
  dashboards: Record<"daily" | "weekly" | "monthly", DashboardSummary>;
  products: ProductItem[];
  sourcing_schedule: SourcingScheduleStatus;
  contents: Record<string, ProductContentData>;
  orders: OrderRecord[];
  cs_tickets: CSTicketRecord[];
}

let snapshotCache: StaticSnapshotData | null = null;

export async function getStaticSnapshot(): Promise<StaticSnapshotData> {
  if (snapshotCache) return snapshotCache;
  const res = await fetch(`${BASE_PATH}/snapshot.json`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error("스냅샷 데이터를 불러오지 못했습니다.");
  }
  snapshotCache = (await res.json()) as StaticSnapshotData;
  return snapshotCache;
}

async function shouldUseStaticSnapshot(): Promise<boolean> {
  if (!IS_STATIC_MODE) return false;
  const activeBase = await resolveActiveApiBase();
  return !activeBase;
}

function simulatePricingLocally(payload: {
  supply_price: number;
  supply_shipping_fee: number;
  target_margin_rate: number;
  tax_type: "GENERAL" | "SIMPLIFIED";
}) {
  const ceil100 = (n: number) => Math.ceil(n / 100) * 100;
  const buildChannel = (channel: "NAVER" | "COUPANG", feeRate: number) => {
    const totalCost = payload.supply_price + payload.supply_shipping_fee;
    const targetM = payload.target_margin_rate / 100;
    const isGeneral = payload.tax_type === "GENERAL";
    // Solve net_profit / price >= targetM
    let price = ceil100(totalCost / Math.max(0.15, 1 - feeRate - targetM - (isGeneral ? 0.04 : 0.015)));
    for (let i = 0; i < 40; i++) {
      const fee = Math.round(price * feeRate);
      const preVat = price - totalCost - fee;
      const vat = isGeneral ? Math.max(0, Math.round(preVat / 11)) : Math.max(0, Math.round(price * 0.015));
      const net = price - totalCost - fee - vat;
      if (net / price >= targetM) break;
      price += 100;
    }
    const fee = Math.round(price * feeRate);
    const preVat = price - totalCost - fee;
    const vat = isGeneral ? Math.max(0, Math.round(preVat / 11)) : Math.max(0, Math.round(price * 0.015));
    const net = price - totalCost - fee - vat;
    const bundleDiscount = Math.round(payload.supply_shipping_fee * 0.5 / 100) * 100;
    const mainPrice = Math.max(price, price * 2 - bundleDiscount);
    const mainCost = payload.supply_price * 2 + payload.supply_shipping_fee;
    const mainFee = Math.round(mainPrice * feeRate);
    const mainPreVat = mainPrice - mainCost - mainFee;
    const mainVat = isGeneral ? Math.max(0, Math.round(mainPreVat / 11)) : Math.max(0, Math.round(mainPrice * 0.015));
    const mainNet = mainPrice - mainCost - mainFee - mainVat;
    return {
      channel,
      supply_price: payload.supply_price,
      supply_shipping_fee: payload.supply_shipping_fee,
      free_shipping: true,
      customer_bundle_discount: bundleDiscount,
      hook_option: {
        channel,
        sale_price: price,
        total_cost: totalCost,
        market_fee_rate: feeRate,
        market_fee: fee,
        vat_difference: vat,
        net_profit: net,
        net_margin_rate: Number(((net / price) * 100).toFixed(2)),
        is_reverse_margin_risk: (net / price) * 100 < 18,
      },
      main_option: {
        channel,
        sale_price: mainPrice,
        total_cost: mainCost,
        market_fee_rate: feeRate,
        market_fee: mainFee,
        vat_difference: mainVat,
        net_profit: mainNet,
        net_margin_rate: Number(((mainNet / mainPrice) * 100).toFixed(2)),
        is_reverse_margin_risk: (mainNet / mainPrice) * 100 < 18,
      },
    };
  };
  return {
    channels: {
      NAVER: buildChannel("NAVER", 0.058),
      COUPANG: buildChannel("COUPANG", 0.108),
    },
    reverse_margin_check: null,
  };
}

async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  const base = await resolveActiveApiBase();
  const isWrite = Boolean(options?.method && options.method !== "GET");
  if (IS_STATIC_MODE && !base && isWrite) {
    throw new Error(
      "현재 GitHub Pages 조회 전용 모드입니다(연결된 라이브 백엔드 없음). PC에서 백엔드가 켜져 있으면 자동 연결되며, 모바일/외부에서 실행하려면 좌측 [라이브 서버 연결 설정]에 백엔드 주소를 입력해 주세요."
    );
  }
  const res = await fetch(`${base}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options?.headers || {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API 오류 (${res.status}): ${text}`);
  }
  return res.json();
}

export function formatKRW(val: number): string {
  return `${Math.round(val).toLocaleString("ko-KR")}원`;
}

export const api = {
  getDashboardSummary: async (period: "daily" | "weekly" | "monthly" = "monthly") => {
    if (await shouldUseStaticSnapshot()) {
      const snap = await getStaticSnapshot();
      return snap.dashboards[period] || snap.dashboards.monthly;
    }
    try {
      return await apiFetch<DashboardSummary>(`/api/dashboard/summary?period=${period}`);
    } catch (err) {
      if (IS_STATIC_MODE) {
        const snap = await getStaticSnapshot();
        return snap.dashboards[period] || snap.dashboards.monthly;
      }
      throw err;
    }
  },
  resolveAlert: (alertId: string) =>
    apiFetch<{ id: string; resolved: boolean }>(
      `/api/dashboard/alerts/${alertId}/resolve`,
      { method: "PATCH" }
    ),

  getProducts: async (status?: string) => {
    const filterItems = (items: ProductItem[]) =>
      status ? items.filter((p) => p.status === status) : items;
    if (await shouldUseStaticSnapshot()) {
      const snap = await getStaticSnapshot();
      return filterItems(snap.products);
    }
    try {
      return await apiFetch<ProductItem[]>(
        status ? `/api/products?status=${status}` : "/api/products"
      );
    } catch (err) {
      if (IS_STATIC_MODE) {
        const snap = await getStaticSnapshot();
        return filterItems(snap.products);
      }
      throw err;
    }
  },
  getSourcingScheduleStatus: async () => {
    if (await shouldUseStaticSnapshot()) {
      const snap = await getStaticSnapshot();
      return snap.sourcing_schedule;
    }
    try {
      return await apiFetch<SourcingScheduleStatus>("/api/products/sourcing/schedule-status");
    } catch (err) {
      if (IS_STATIC_MODE) {
        const snap = await getStaticSnapshot();
        return snap.sourcing_schedule;
      }
      throw err;
    }
  },
  runSourcing: (
    keywords: string[],
    taxType: "GENERAL" | "SIMPLIFIED" = "GENERAL",
    autoSelectKeywords = false
  ) =>
    apiFetch<any>("/api/products/sourcing/run", {
      method: "POST",
      body: JSON.stringify({
        keywords,
        tax_type: taxType,
        auto_select_keywords: autoSelectKeywords,
      }),
    }),
  runMidnightSourcingNow: () =>
    apiFetch<any>("/api/products/sourcing/run-midnight-now", {
      method: "POST",
    }),
  simulatePricing: async (payload: {
    supply_price: number;
    supply_shipping_fee: number;
    target_margin_rate: number;
    tax_type: "GENERAL" | "SIMPLIFIED";
    current_hook_price?: number;
  }) => {
    if (await shouldUseStaticSnapshot()) {
      return simulatePricingLocally(payload);
    }
    try {
      return await apiFetch<any>("/api/products/pricing/simulate", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (err) {
      if (IS_STATIC_MODE) return simulatePricingLocally(payload);
      throw err;
    }
  },
  updateProductStatus: (
    productId: string,
    status: "PENDING" | "ACTIVE" | "OUT_OF_STOCK" | "HALTED"
  ) =>
    apiFetch<ProductItem>(`/api/products/${productId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  repriceProduct: (
    productId: string,
    newSupplyPrice: number,
    newSupplyShippingFee: number
  ) =>
    apiFetch<any>(`/api/products/${productId}/reprice`, {
      method: "POST",
      body: JSON.stringify({
        new_supply_price: newSupplyPrice,
        new_supply_shipping_fee: newSupplyShippingFee,
        auto_apply: true,
      }),
    }),
  deleteProduct: (productId: string) =>
    apiFetch<any>(`/api/products/${productId}`, {
      method: "DELETE",
    }),
  cleanupNonActiveProducts: () =>
    apiFetch<any>("/api/products/cleanup-non-active", {
      method: "POST",
    }),
  getApprovalQueue: async (): Promise<ApprovalQueueSnapshot> => {
    if (await shouldUseStaticSnapshot()) {
      return {
        is_busy: false,
        processing: null,
        waiting: [],
        waiting_count: 0,
        held_failed: [],
        completed: [],
        by_product_id: {},
      };
    }
    return apiFetch<ApprovalQueueSnapshot>("/api/products/approval-queue");
  },
  approveAndPublishProduct: (productId: string, apiKey?: string) =>
    apiFetch<{
      already_queued: boolean;
      job: ApprovalJobItem;
      queue: ApprovalQueueSnapshot;
    }>(`/api/products/${productId}/approve-and-publish`, {
      method: "POST",
      body: JSON.stringify(apiKey ? { api_key: apiKey } : {}),
    }),
  retryApprovalJob: (jobId: string, apiKey?: string) =>
    apiFetch<{
      retried: boolean;
      job: ApprovalJobItem;
      queue: ApprovalQueueSnapshot;
    }>(`/api/products/approval-queue/${jobId}/retry`, {
      method: "POST",
      body: JSON.stringify(apiKey ? { api_key: apiKey } : {}),
    }),
  dismissApprovalJob: (jobId: string) =>
    apiFetch<{ deleted: boolean; job_id: string }>(
      `/api/products/approval-queue/${jobId}`,
      { method: "DELETE" }
    ),

  getSupplierCatalogSummary: async () => {
    if (await shouldUseStaticSnapshot()) {
      return { catalogs: [] as Array<{ supplier_name: string; item_count: number; updated_at: string | null }>, total_items: 0 };
    }
    return apiFetch<{
      catalogs: Array<{ supplier_name: string; item_count: number; updated_at: string | null }>;
      total_items: number;
    }>("/api/products/catalog/summary");
  },
  uploadSupplierCatalog: (payload: {
    supplier_name: string;
    filename: string;
    content_base64: string;
  }) =>
    apiFetch<{
      supplier_name: string;
      filename: string;
      imported_count: number;
      updated_count: number;
      skipped_count: number;
      total_catalog_count: number;
    }>("/api/products/catalog/upload", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  clearSupplierCatalog: (supplierName: string) =>
    apiFetch<{ supplier_name: string; deleted_count: number }>(
      `/api/products/catalog/${encodeURIComponent(supplierName)}`,
      { method: "DELETE" }
    ),

  getContent: async (productId: string) => {
    if (await shouldUseStaticSnapshot()) {
      const snap = await getStaticSnapshot();
      const hit = snap.contents[productId];
      if (!hit) throw new Error("아직 상세페이지가 생성되지 않은 상품입니다.");
      return rewriteContentAssets(hit);
    }
    try {
      const liveBase = await resolveActiveApiBase();
      const data = await apiFetch<ProductContentData>(`/api/contents/${productId}`);
      return rewriteContentAssets(data, liveBase);
    } catch (err) {
      if (IS_STATIC_MODE) {
        const snap = await getStaticSnapshot();
        const hit = snap.contents[productId];
        if (hit) return rewriteContentAssets(hit);
      }
      throw err;
    }
  },
  generateContent: async (
    productId: string,
    dispatchWebhook = false,
    tone: "brand" | "premium" | "deal" = "brand",
    apiKey?: string
  ) => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<any>(`/api/contents/${productId}/generate`, {
      method: "POST",
      body: JSON.stringify({
        dispatch_webhook: dispatchWebhook,
        tone,
        ...(apiKey ? { api_key: apiKey } : {}),
      }),
    });
    return rewriteContentAssets(res, liveBase);
  },
  saveBuilderState: async (productId: string, builderState: BuilderState) => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<any>(`/api/contents/${productId}/builder/save`, {
      method: "POST",
      body: JSON.stringify({ builder_state: builderState }),
    });
    return rewriteContentAssets(res, liveBase);
  },
  generateSectionImage: async (
    productId: string,
    payload: {
      section_key: string;
      prompt?: string;
      aspect_ratio?: string;
      api_key?: string;
    }
  ) => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<any>(`/api/contents/${productId}/builder/generate-image`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    return rewriteContentAssets(res, liveBase);
  },
  composeCutoutImage: async (
    productId: string,
    payload: {
      section_key?: string;
      aspect_ratio?: string;
      source_image_url?: string;
    }
  ) => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<any>(`/api/contents/${productId}/builder/compose-cutout`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    return rewriteContentAssets(res, liveBase);
  },
  planDramaShortform: async (
    productId: string,
    payload: {
      user_concept?: string;
      drama_title?: string;
      subtitles?: string[];
      dialogues?: string[];
      store_cta_text?: string;
      bgm_mood?: "warm_drama" | "cozy_lofi" | "bright_daily";
      api_key?: string;
    }
  ) =>
    apiFetch<{ product_id: string; scenario: any }>(
      `/api/contents/${productId}/shortform/plan`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  generateDramaShortform: async (
    productId: string,
    payload: {
      drama_title?: string;
      scenario_text?: string;
      subtitles?: string[];
      dialogues?: string[];
      store_cta_text?: string;
      bgm_mood?: "warm_drama" | "cozy_lofi" | "bright_daily";
      duration_seconds?: number;
      aspect_ratio?: "9:16" | "16:9" | "1:1";
      include_dialogue?: boolean;
      include_subtitles?: boolean;
      api_key?: string;
    }
  ) => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<any>(`/api/contents/${productId}/shortform/generate`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    return rewriteContentAssets(res, liveBase);
  },
  remasterDramaShortform: async (
    productId: string,
    payload?: {
      drama_title?: string;
      store_cta_text?: string;
      bgm_mood?: "warm_drama" | "cozy_lofi" | "bright_daily";
      aspect_ratio?: "9:16" | "16:9" | "1:1";
    }
  ) => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<any>(`/api/contents/${productId}/shortform/remaster`, {
      method: "POST",
      body: JSON.stringify(payload || {}),
    });
    return rewriteContentAssets(res, liveBase);
  },
  getShortformReviewList: async (): Promise<ShortformReviewItem[]> => {
    const liveBase = await resolveActiveApiBase();
    const res = await apiFetch<{ items: ShortformReviewItem[]; count: number }>(
      `/api/contents/shortform/review-list`
    );
    return (res.items || []).map((item) => ({
      ...item,
      video_url: prefixAssetPath(item.video_url || "", liveBase),
      gif_url: prefixAssetPath(item.gif_url || "", liveBase),
      first_frame_url: prefixAssetPath(item.first_frame_url || "", liveBase),
      raw_clip_urls: Array.isArray(item.raw_clip_urls)
        ? item.raw_clip_urls.map((u) => prefixAssetPath(u || "", liveBase))
        : [],
    }));
  },
  publishToNaverSmartStore: (
    productId: string,
    payload?: { leaf_category_id?: string; display_status?: "ON" | "WAIT" }
  ) =>
    apiFetch<any>(`/api/contents/${productId}/publish/naver`, {
      method: "POST",
      body: JSON.stringify(payload || { display_status: "ON" }),
    }),
  getExcelExportUrl: (profile: "SABANGNET" | "FLEXG") =>
    `${getLiveApiBase() || autoLocalBackendUrl || ""}/api/contents/export/excel?profile=${profile}`,

  getOrders: async () => {
    if (await shouldUseStaticSnapshot()) {
      const snap = await getStaticSnapshot();
      return snap.orders;
    }
    try {
      return await apiFetch<OrderRecord[]>("/api/orders");
    } catch (err) {
      if (IS_STATIC_MODE) {
        const snap = await getStaticSnapshot();
        return snap.orders;
      }
      throw err;
    }
  },
  runInventorySync: () =>
    apiFetch<any>("/api/orders/worker/inventory-sync", { method: "POST" }),
  runAutoOrder: () =>
    apiFetch<any>("/api/orders/worker/auto-order", { method: "POST" }),
  runTrackingSync: () =>
    apiFetch<any>("/api/orders/worker/tracking-sync", { method: "POST" }),

  getCSTickets: async () => {
    if (await shouldUseStaticSnapshot()) {
      const snap = await getStaticSnapshot();
      return snap.cs_tickets;
    }
    try {
      return await apiFetch<CSTicketRecord[]>("/api/cs/tickets");
    } catch (err) {
      if (IS_STATIC_MODE) {
        const snap = await getStaticSnapshot();
        return snap.cs_tickets;
      }
      throw err;
    }
  },
  submitCSInquiry: (payload: {
    market_name: string;
    market_order_id?: string;
    customer_message: string;
    has_attachment: boolean;
    attachment_description?: string;
    delay_days: number;
  }) =>
    apiFetch<any>("/api/cs/inquiries", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
