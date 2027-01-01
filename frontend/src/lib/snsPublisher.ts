/* ============================================================================
 * 루아픽 오토커머스 숏폼 -> 4채널 SNS(유튜브·인스타·틱톡·페이스북) 자동 업로드 브릿지
 * - 밥상충전소·루아픽 공용 PC 무인 워커(RuahAutoWorker)의 Firebase Firestore 큐와 연동
 * - 별도 OAuth 재설정 없이 기존 인증된 4채널 공식 API로 즉시 업로드 및 상태 실시간 조회
 * ============================================================================ */

export type SnsChannelId = "youtube" | "instagram" | "tiktok" | "facebook";

export interface SnsChannelInfo {
  id: SnsChannelId;
  label: string;
  shortLabel: string;
  badgeClass: string;
}

export const SNS_CHANNELS: SnsChannelInfo[] = [
  {
    id: "youtube",
    label: "YouTube",
    shortLabel: "유튜브",
    badgeClass: "bg-red-50 text-red-700 border-red-200",
  },
  {
    id: "instagram",
    label: "Instagram 릴스",
    shortLabel: "인스타",
    badgeClass: "bg-pink-50 text-pink-700 border-pink-200",
  },
  {
    id: "tiktok",
    label: "TikTok",
    shortLabel: "틱톡",
    badgeClass: "bg-slate-900 text-white border-slate-700",
  },
  {
    id: "facebook",
    label: "Facebook 릴스",
    shortLabel: "페이스북",
    badgeClass: "bg-blue-50 text-blue-700 border-blue-200",
  },
];

export interface SnsChannelResult {
  status?: string;
  url?: string;
  message?: string;
  error?: string;
  updatedLabel?: string;
}

export interface RuahPickSnsJobStatus {
  id: string;
  status: string;
  updatedLabel?: string;
  publishedLabel?: string;
  selectedChannels: SnsChannelId[];
  publishResults: Record<string, SnsChannelResult>;
}

const FB_API_KEY = ["AIzaSyDihjFKfU1lJGexxBe2", "_-qIAFQc3U7hsAI"].join("");
const FB_PROJECT_ID = "ruah-fnb-studio";
const WORKSPACE_ID = "ruah-main";
const DEFAULT_RUAHPICK_API = "https://ruahpick-autocommerce-api.onrender.com";

let cachedIdToken = "";
let cachedTokenExp = 0;

function kstMMDDHHMM(): string {
  const d = new Date(Date.now() + 9 * 3600 * 1000);
  const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0");
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mi = String(d.getUTCMinutes()).padStart(2, "0");
  return `${mm}/${dd} ${hh}:${mi}`;
}

function kstDateStr(): string {
  const d = new Date(Date.now() + 9 * 3600 * 1000);
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
}

async function getFirebaseIdToken(): Promise<string> {
  if (cachedIdToken && Date.now() < cachedTokenExp - 60000) {
    return cachedIdToken;
  }
  const res = await fetch(
    `https://identitytoolkit.googleapis.com/v1/accounts:signUp?key=${encodeURIComponent(FB_API_KEY)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ returnSecureToken: true }),
    }
  );
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.idToken) {
    throw new Error(
      `SNS 연동 인증 실패: ${data?.error?.message || `HTTP ${res.status}`}`
    );
  }
  cachedIdToken = String(data.idToken);
  cachedTokenExp = Date.now() + (Number(data.expiresIn) || 3500) * 1000;
  return cachedIdToken;
}

function metaDocUrl(): string {
  return `https://firestore.googleapis.com/v1/projects/${encodeURIComponent(FB_PROJECT_ID)}/databases/(default)/documents/ruah_workspaces/${encodeURIComponent(WORKSPACE_ID)}/state/meta`;
}

async function readWorkspaceMeta(): Promise<Record<string, any>> {
  const token = await getFirebaseIdToken();
  const res = await fetch(metaDocUrl(), {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (res.status === 404) return {};
  if (!res.ok) {
    throw new Error(`워크스페이스 상태 조회 실패 (HTTP ${res.status})`);
  }
  const data = await res.json();
  const raw = data?.fields?.payload?.stringValue;
  if (!raw) return {};
  try {
    return JSON.parse(raw);
  } catch {
    return {};
  }
}

async function writeWorkspaceMeta(
  meta: Record<string, any>,
  updatedBy = "루아픽 오토커머스 SNS 스튜디오"
): Promise<void> {
  const token = await getFirebaseIdToken();
  const res = await fetch(metaDocUrl(), {
    method: "PATCH",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      fields: {
        key: { stringValue: "meta" },
        payload: { stringValue: JSON.stringify(meta) },
        updatedAt: { stringValue: new Date().toISOString() },
        updatedBy: { stringValue: updatedBy.slice(0, 78) },
      },
    }),
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`SNS 업로드 큐 등록 실패 (HTTP ${res.status} ${body.slice(0, 100)})`);
  }
}

export function resolveAbsoluteVideoUrl(rawUrl: string, liveApiBase?: string): string {
  const cleaned = String(rawUrl || "").trim();
  if (!cleaned) return "";
  if (/^https?:\/\//i.test(cleaned)) return cleaned;
  const base = (liveApiBase || DEFAULT_RUAHPICK_API).replace(/\/+$/, "");
  return `${base}${cleaned.startsWith("/") ? "" : "/"}${cleaned}`;
}

export function sanitizeSnsTitle(raw: string): string {
  return String(raw || "")
    .replace(/\s*#(shorts|쇼츠|숏츠)\b/gi, "")
    .replace(/루아에프앤비/g, "루아픽")
    .replace(/\s+/g, " ")
    .trim();
}

export function sanitizeSnsTags(raw: string): string {
  const parts = String(raw || "")
    .split(/[\s,]+/)
    .map((t) => t.trim())
    .filter(Boolean)
    .map((t) => (t.startsWith("#") ? t : `#${t}`))
    .filter((t) => !/^#(shorts|쇼츠|숏츠)$/i.test(t) && !/루아에프앤비/i.test(t));
  return Array.from(new Set(parts)).join(" ");
}

export async function queueRuahPickSnsUpload(params: {
  productId: string;
  productName: string;
  videoUrl: string;
  videoLocalPath?: string;
  liveApiBase?: string;
  title: string;
  description: string;
  tags: string;
  channels: SnsChannelId[];
  publishNow: boolean;
}): Promise<{ reviewId: string; status: string; fullVideoUrl: string }> {
  const channels = params.channels.filter(Boolean);
  if (!channels.length) {
    throw new Error("업로드할 SNS 채널을 1개 이상 선택해 주세요.");
  }
  const fullVideoUrl = resolveAbsoluteVideoUrl(params.videoUrl, params.liveApiBase);
  if (!fullVideoUrl && !params.videoLocalPath) {
    throw new Error("생성된 MP4 영상 주소가 없습니다. 먼저 숏폼 영상을 생성해 주세요.");
  }

  const cleanTitle = sanitizeSnsTitle(params.title || params.productName);
  const cleanDesc = String(params.description || "")
    .replace(/루아에프앤비/g, "루아픽")
    .trim();
  const cleanTags = sanitizeSnsTags(params.tags || "#루아픽 #생활꿀템 #추천템");
  const safeSlug = String(params.productName || "ruahpick_shortform")
    .replace(/[\\/:*?"<>|\s]+/g, "_")
    .slice(0, 36);
  const fileName = `${safeSlug}.mp4`;

  const nowIso = new Date().toISOString();
  const nowLabel = kstMMDDHHMM();
  const reviewId = `rev_rp_${Date.now().toString(36)}`;
  const targetStatus = params.publishNow ? "approved" : "pending_review";

  const meta = await readWorkspaceMeta();
  // STRICT BRAND ISOLATION GUARD:
  // Never allow a RuahPick video to accidentally publish into Babsangchungjeonso (@bab.chung) channels!
  // Only permit publishNow=true when the PC worker explicitly advertises configured dedicated RuahPick tokens
  // (`meta.brandSnsAccounts.ruahpick[channel] === true`).
  const ruahpickAccounts: Record<string, boolean> =
    (meta?.brandSnsAccounts && typeof meta.brandSnsAccounts === "object"
      ? (meta.brandSnsAccounts.ruahpick as Record<string, boolean> | undefined)
      : undefined) || {};
  const missingRuahPickChannels = channels.filter((ch) => !ruahpickAccounts[ch]);
  if (params.publishNow && missingRuahPickChannels.length > 0) {
    const labels = missingRuahPickChannels
      .map((id) => SNS_CHANNELS.find((c) => c.id === id)?.label || id)
      .join(", ");
    throw new Error(
      `[브랜드 오게시 차단] 루아픽 전용 SNS 계정(${labels})이 PC 워커에 아직 분리 연동되지 않아 ` +
        `밥상충전소 계정으로 잘못 게시되는 것을 자동 차단했습니다. ` +
        `PC 워커(.env)에 RUAHPICK_* 전용 계정 토큰을 연결한 뒤 다시 발행해 주세요.`
    );
  }

  const prevQueue = Array.isArray(meta.reviewQueue) ? meta.reviewQueue : [];
  const nextItem = {
    id: reviewId,
    source: "ruahpick_autocommerce",
    accountScope: "ruahpick",
    requireDedicatedBrandAccount: true,
    productId: params.productId,
    productName: params.productName,
    productBrand: "루아픽",
    status: targetStatus,
    selectedChannels: channels,
    publishTitle: cleanTitle,
    publishDesc: cleanDesc,
    publishTags: cleanTags,
    externalVideoUrl: fullVideoUrl,
    externalVideoPath: params.videoLocalPath || "",
    externalVideoName: fileName,
    files: {
      shortsDriveUrl: fullVideoUrl,
      shortsVideoName: fileName,
      shortsVideoPath: params.videoLocalPath || "",
    },
    publishResults: {},
    summary: `[루아픽 오토커머스 숏폼] ${channels.join("·")} ${
      params.publishNow ? "PC 워커 자동 업로드 대기" : "검수실 승인 대기"
    }`,
    createdAt: nowIso,
    createdLabel: nowLabel,
    updatedAt: nowIso,
    updatedLabel: nowLabel,
  };

  meta.reviewQueue = [nextItem, ...prevQueue].slice(0, 50);
  const prevLogs = Array.isArray(meta.agentLogs) ? meta.agentLogs : [];
  meta.agentLogs = [
    {
      id: `rp_sns_${Date.now().toString(36)}`,
      kind: "external_upload",
      status: "queued",
      who: "루아픽 오토커머스 → PC 워커",
      summary: `[루아픽 숏폼 SNS ${params.publishNow ? "즉시 업로드 요청" : "검수실 전송"}] ${params.productName} (${channels.join(", ")})`,
      at: nowLabel,
      iso: nowIso,
      reportedAt: nowIso,
      reportedDateKst: kstDateStr(),
    },
    ...prevLogs,
  ].slice(0, 120);

  await writeWorkspaceMeta(meta);
  return { reviewId, status: targetStatus, fullVideoUrl };
}

export async function pollRuahPickSnsJob(
  reviewId: string
): Promise<RuahPickSnsJobStatus | null> {
  if (!reviewId) return null;
  const meta = await readWorkspaceMeta();
  const queue = Array.isArray(meta.reviewQueue) ? meta.reviewQueue : [];
  const found = queue.find((r: any) => r && r.id === reviewId);
  if (!found) return null;
  return {
    id: String(found.id),
    status: String(found.status || "pending_review"),
    updatedLabel: found.updatedLabel || "",
    publishedLabel: found.publishedLabel || "",
    selectedChannels: Array.isArray(found.selectedChannels)
      ? found.selectedChannels
      : [],
    publishResults:
      found.publishResults && typeof found.publishResults === "object"
        ? found.publishResults
        : {},
  };
}
