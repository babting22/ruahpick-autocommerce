// Empty default uses same-origin Next.js /api/* rewrite proxy (works on localhost, Cloudflare Tunnel, and Vercel)
export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");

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

export interface BuilderState {
  version: string;
  tone: "brand" | "premium" | "deal";
  seo_title: string;
  hero_source_image?: string;
  cutout_image?: string;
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

async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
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
  getDashboardSummary: (period: "daily" | "weekly" | "monthly" = "monthly") =>
    apiFetch<DashboardSummary>(`/api/dashboard/summary?period=${period}`),
  resolveAlert: (alertId: string) =>
    apiFetch<{ id: string; resolved: boolean }>(
      `/api/dashboard/alerts/${alertId}/resolve`,
      { method: "PATCH" }
    ),

  getProducts: (status?: string) =>
    apiFetch<ProductItem[]>(
      status ? `/api/products?status=${status}` : "/api/products"
    ),
  getSourcingScheduleStatus: () =>
    apiFetch<SourcingScheduleStatus>("/api/products/sourcing/schedule-status"),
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
  simulatePricing: (payload: {
    supply_price: number;
    supply_shipping_fee: number;
    target_margin_rate: number;
    tax_type: "GENERAL" | "SIMPLIFIED";
    current_hook_price?: number;
  }) =>
    apiFetch<any>("/api/products/pricing/simulate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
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

  getContent: (productId: string) =>
    apiFetch<ProductContentData>(`/api/contents/${productId}`),
  generateContent: (
    productId: string,
    dispatchWebhook = false,
    tone: "brand" | "premium" | "deal" = "brand",
    apiKey?: string
  ) =>
    apiFetch<any>(`/api/contents/${productId}/generate`, {
      method: "POST",
      body: JSON.stringify({
        dispatch_webhook: dispatchWebhook,
        tone,
        ...(apiKey ? { api_key: apiKey } : {}),
      }),
    }),
  saveBuilderState: (productId: string, builderState: BuilderState) =>
    apiFetch<any>(`/api/contents/${productId}/builder/save`, {
      method: "POST",
      body: JSON.stringify({ builder_state: builderState }),
    }),
  generateSectionImage: (
    productId: string,
    payload: {
      section_key: string;
      prompt?: string;
      aspect_ratio?: string;
      api_key?: string;
    }
  ) =>
    apiFetch<any>(`/api/contents/${productId}/builder/generate-image`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  composeCutoutImage: (
    productId: string,
    payload: {
      section_key?: string;
      aspect_ratio?: string;
      source_image_url?: string;
    }
  ) =>
    apiFetch<any>(`/api/contents/${productId}/builder/compose-cutout`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  publishToNaverSmartStore: (
    productId: string,
    payload?: { leaf_category_id?: string; display_status?: "ON" | "WAIT" }
  ) =>
    apiFetch<any>(`/api/contents/${productId}/publish/naver`, {
      method: "POST",
      body: JSON.stringify(payload || { display_status: "ON" }),
    }),
  getExcelExportUrl: (profile: "SABANGNET" | "FLEXG") =>
    `${API_BASE}/api/contents/export/excel?profile=${profile}`,

  getOrders: () => apiFetch<OrderRecord[]>("/api/orders"),
  runInventorySync: () =>
    apiFetch<any>("/api/orders/worker/inventory-sync", { method: "POST" }),
  runAutoOrder: () =>
    apiFetch<any>("/api/orders/worker/auto-order", { method: "POST" }),
  runTrackingSync: () =>
    apiFetch<any>("/api/orders/worker/tracking-sync", { method: "POST" }),

  getCSTickets: () => apiFetch<CSTicketRecord[]>("/api/cs/tickets"),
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
