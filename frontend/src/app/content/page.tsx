"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Camera,
  Copy,
  Download,
  ExternalLink,
  EyeOff,
  Film,
  ImageDown,
  KeyRound,
  Layers,
  LayoutTemplate,
  Maximize2,
  Minimize2,
  Play,
  RefreshCw,
  Save,
  Scissors,
  Send,
  ShieldCheck,
  Sparkles,
  Wand2,
  X,
} from "lucide-react";
import {
  api,
  BuilderSectionMeta,
  BuilderState,
  getLiveApiBase,
  ProductContentData,
  ProductItem,
  ShortformReviewItem,
} from "@/lib/api";
import { downloadDetailPagePng } from "@/lib/detailPngExporter";
import {
  pollRuahPickSnsJob,
  queueRuahPickSnsUpload,
  RuahPickSnsJobStatus,
  sanitizeSnsTags,
  sanitizeSnsTitle,
  SNS_CHANNELS,
  SnsChannelId,
} from "@/lib/snsPublisher";

const API_KEY_STORAGE = "acs_gemini_api_key_override";

const FALLBACK_SECTION_META: Record<string, BuilderSectionMeta> = {
  hero: { num: "01", name: "히어로 배너", needsImage: true, defaultRatio: "4:3", photoRole: "상품 메인 화보" },
  problem: { num: "02", name: "공감 · 문제 제기", needsImage: true, defaultRatio: "3:2", photoRole: "일상 공감 연출컷" },
  checkpoints: { num: "03", name: "핵심 소구점 3가지", needsImage: false, defaultRatio: "16:9", photoRole: "특장점 와이드 컷" },
  quality: { num: "04", name: "소재 · 품질 스토리", needsImage: true, defaultRatio: "4:3", photoRole: "초근접 소재·마감 디테일" },
  process: { num: "05", name: "선별 · 검수 공정", needsImage: true, defaultRatio: "3:2", photoRole: "브랜드 검수·스튜디오 컷" },
  usage: { num: "06", name: "추천 활용법 · 실착용", needsImage: true, defaultRatio: "4:3", photoRole: "실사용 라이프스타일 룩북" },
  options_reviews: { num: "07", name: "1+1 옵션 · 고객 리뷰 · FAQ", needsImage: true, defaultRatio: "4:3", photoRole: "구성·활용 라이프스타일" },
  delivery: { num: "08", name: "스펙 · 안심 배송 안내", needsImage: false, defaultRatio: "3:2", photoRole: "친환경 안심 포장 컷" },
};

const FALLBACK_ASPECT_SPECS: Record<string, { w: number; h: number; label: string }> = {
  "4:3": { w: 860, h: 645, label: "4:3 표준 상세컷 (860×645)" },
  "3:2": { w: 860, h: 573, label: "3:2 와이드 연출컷 (860×573)" },
  "16:9": { w: 860, h: 484, label: "16:9 배너 컷 (860×484)" },
  "1:1": { w: 860, h: 860, label: "1:1 정방형 상품컷 (860×860)" },
  "3:4": { w: 860, h: 1147, label: "3:4 세로형 화보 (860×1147)" },
};

export default function ContentStudioPage() {
  const [products, setProducts] = useState<ProductItem[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [content, setContent] = useState<ProductContentData | null>(null);
  const [builderState, setBuilderState] = useState<BuilderState | null>(null);
  const [tone, setTone] = useState<"brand" | "premium" | "deal">("brand");
  const [activeTab, setActiveTab] = useState<"preview" | "sections">("preview");
  const [generating, setGenerating] = useState(false);
  const [savingBuilder, setSavingBuilder] = useState(false);
  const [compositing, setCompositing] = useState(false);
  const [batchGenerating, setBatchGenerating] = useState(false);
  const [generatingSec, setGeneratingSec] = useState<string | null>(null);
  const [exportingPng, setExportingPng] = useState(false);
  const [publishingNaver, setPublishingNaver] = useState(false);
  const [naverPublishResult, setNaverPublishResult] = useState<any>(null);
  const [showKeyInput, setShowKeyInput] = useState(false);
  const [apiKeyOverride, setApiKeyOverride] = useState("");
  const [previewExpanded, setPreviewExpanded] = useState(false);
  const [iframeAutoHeight, setIframeAutoHeight] = useState<number>(1200);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [showRegistered, setShowRegistered] = useState(false);

  // Drama-style live-action shortform studio state (4-agent crew: scenario + dialogue + BGM + Ruah Pick CTA)
  const [dramaTitle, setDramaTitle] = useState("");
  const [dramaScenario, setDramaScenario] = useState("");
  const [dramaSubtitles, setDramaSubtitles] = useState<string[]>(["", "", "", ""]);
  const [dramaDialogues, setDramaDialogues] = useState<string[]>(["", "", "", ""]);
  const [dramaStoreCta, setDramaStoreCta] = useState("루아픽 스토어에서 지금 확인하기 →");
  const [dramaBgmMood, setDramaBgmMood] = useState<"warm_drama" | "cozy_lofi" | "bright_daily">("warm_drama");
  const [dramaAgentLogs, setDramaAgentLogs] = useState<Array<{ agent: string; status: string; score?: number; note: string }>>([]);
  const [dramaDuration, setDramaDuration] = useState<number>(18);
  const [dramaRatio, setDramaRatio] = useState<"9:16" | "16:9" | "1:1">("9:16");
  const [planningShortform, setPlanningShortform] = useState(false);
  const [generatingShortform, setGeneratingShortform] = useState(false);
  const [remasteringShortform, setRemasteringShortform] = useState(false);
  const [shortformError, setShortformError] = useState<string | null>(null);

  // In-app Auto-Commerce Video Review Modal (no need to leave to work-studio!)
  const [reviewModalOpen, setReviewModalOpen] = useState(false);
  const [reviewItems, setReviewItems] = useState<ShortformReviewItem[]>([]);
  const [loadingReviewList, setLoadingReviewList] = useState(false);
  const [reviewSelectedId, setReviewSelectedId] = useState<string>("");
  const [reviewMediaTab, setReviewMediaTab] = useState<"mp4" | "gif" | "raw">("mp4");

  // 4-Channel SNS Auto-Upload state (YouTube · Instagram · TikTok · Facebook via PC Auto-Worker)
  const [snsChannels, setSnsChannels] = useState<SnsChannelId[]>([
    "youtube",
    "instagram",
    "tiktok",
    "facebook",
  ]);
  const [snsTitle, setSnsTitle] = useState("");
  const [snsDesc, setSnsDesc] = useState("");
  const [snsTags, setSnsTags] = useState("#루아픽 #생활꿀템 #자취필수템 #추천템");
  const [snsPublishing, setSnsPublishing] = useState(false);
  const [snsError, setSnsError] = useState<string | null>(null);
  const [snsJobStatus, setSnsJobStatus] = useState<RuahPickSnsJobStatus | null>(null);
  const snsSectionRef = useRef<HTMLDivElement | null>(null);

  const isSmartStoreRegistered = (p: ProductItem) =>
    Boolean(p.specs?.["스마트스토어원상품번호"] || p.specs?.["스마트스토어상품번호"]);

  const registeredCount = products.filter(isSmartStoreRegistered).length;
  const visibleProducts = showRegistered
    ? products
    : products.filter((p) => !isSmartStoreRegistered(p));

  const measureIframeHeight = () => {
    try {
      const doc = iframeRef.current?.contentDocument;
      const h = doc?.documentElement?.scrollHeight || doc?.body?.scrollHeight || 0;
      if (h > 600) {
        setIframeAutoHeight(h + 24);
      }
    } catch {
      // ignore cross-origin
    }
  };

  const selectedProduct = products.find((p) => p.id === selectedId) || null;
  const sectionMeta = content?.section_meta || FALLBACK_SECTION_META;
  const aspectSpecs = content?.aspect_specs || FALLBACK_ASPECT_SPECS;

  useEffect(() => {
    try {
      const saved = localStorage.getItem(API_KEY_STORAGE) || "";
      if (saved) setApiKeyOverride(saved);
    } catch {
      // ignore storage error
    }
    api.getProducts().then((list) => {
      setProducts(list);
      const unregistered = list.filter((p) => !isSmartStoreRegistered(p));
      if (unregistered.length === 0 && list.length > 0) {
        setShowRegistered(true);
        const preferred = list.find((p) => p.has_content) || list[0];
        setSelectedId(preferred.id);
      } else if (unregistered.length > 0) {
        const preferred = unregistered.find((p) => p.has_content) || unregistered[0];
        setSelectedId(preferred.id);
      }
    });
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setContent(null);
      setBuilderState(null);
      return;
    }
    if (visibleProducts.length > 0 && !visibleProducts.some((p) => p.id === selectedId)) {
      setSelectedId(visibleProducts[0].id);
      return;
    }
    if (visibleProducts.length === 0 && !showRegistered && products.length > 0) {
      setSelectedId("");
      return;
    }
    setErrorMsg(null);
    setShortformError(null);
    api
      .getContent(selectedId)
      .then((res) => {
        setContent(res);
        setBuilderState(res.builder_state || null);
        if (res.builder_state?.tone) setTone(res.builder_state.tone);
        const tsf = res.builder_state?.top_shortform;
        const sfScript = (res.shortform_script || {}) as Record<string, any>;
        setDramaTitle(tsf?.drama_title || sfScript.drama_title || "");
        setDramaScenario(tsf?.scenario_summary || sfScript.scenario_summary || "");
        setDramaStoreCta(tsf?.store_cta_text || "루아픽 스토어에서 지금 확인하기 →");
        if (tsf?.bgm_mood) setDramaBgmMood(tsf.bgm_mood);

        // Pre-fill 4-channel SNS upload fields cleanly (no #Shorts/#쇼츠/#숏츠, Ruah Pick brand)
        const curProd = products.find((p) => p.id === selectedId);
        const baseTitle = sanitizeSnsTitle(
          tsf?.drama_title || sfScript.drama_title || curProd?.product_name || ""
        );
        setSnsTitle(baseTitle);
        const ctaLine =
          tsf?.store_cta_text || "루아픽 스토어에서 지금 확인해 보세요!";
        const prodLine = curProd?.product_name
          ? `${curProd.product_name}\n${tsf?.curiosity_line ? `${tsf.curiosity_line}\n\n` : ""}${ctaLine}\n루아픽 스마트스토어: https://smartstore.naver.com/`
          : ctaLine;
        setSnsDesc(prodLine);
        const rawTags = Array.isArray(sfScript.hashtags) && sfScript.hashtags.length
          ? sfScript.hashtags.join(" ")
          : "#루아픽 #생활꿀템 #추천템 #자취필수템";
        setSnsTags(sanitizeSnsTags(`${rawTags} #루아픽`));
        setSnsError(null);
        setSnsJobStatus(null);
        setDramaAgentLogs(Array.isArray(tsf?.agent_logs) ? tsf.agent_logs : []);
        const scenes = Array.isArray(tsf?.scenes)
          ? tsf.scenes
          : Array.isArray(sfScript.scenes)
            ? sfScript.scenes
            : [];
        if (scenes.length > 0) {
          setDramaSubtitles([
            String(scenes[0]?.korean_subtitle || ""),
            String(scenes[1]?.korean_subtitle || ""),
            String(scenes[2]?.korean_subtitle || ""),
            String(scenes[3]?.korean_subtitle || ""),
          ]);
          setDramaDialogues([
            String(scenes[0]?.dialogue || scenes[0]?.korean_subtitle || ""),
            String(scenes[1]?.dialogue || scenes[1]?.korean_subtitle || ""),
            String(scenes[2]?.dialogue || scenes[2]?.korean_subtitle || ""),
            String(scenes[3]?.dialogue || scenes[3]?.korean_subtitle || ""),
          ]);
        } else {
          setDramaSubtitles([
            String(sfScript.hook_0_3s || ""),
            String(sfScript.body_3_12s || ""),
            "",
            String(sfScript.cta_12_15s || ""),
          ]);
          setDramaDialogues(["", "", "", ""]);
        }
        if (tsf?.status === "FAILED" && tsf.failure_reason) {
          setShortformError(tsf.failure_reason);
        }
      })
      .catch(() => {
        setContent(null);
        setBuilderState(null);
      });
  }, [selectedId, showRegistered, products]);

  const handlePlanDramaShortform = async () => {
    if (!selectedId) return;
    setPlanningShortform(true);
    setShortformError(null);
    setNotice(null);
    try {
      const res = await api.planDramaShortform(selectedId, {
        user_concept: dramaScenario.trim() || undefined,
        drama_title: dramaTitle.trim() || undefined,
        subtitles: dramaSubtitles.some((s) => s.trim()) ? dramaSubtitles : undefined,
        dialogues: dramaDialogues.some((d) => d.trim()) ? dramaDialogues : undefined,
        store_cta_text: dramaStoreCta.trim() || undefined,
        bgm_mood: dramaBgmMood,
        api_key: apiKeyOverride.trim() || undefined,
      });
      const sc = res.scenario || {};
      setDramaTitle(sc.drama_title || "");
      setDramaScenario(sc.scenario_summary || "");
      if (sc.store_cta_text) setDramaStoreCta(sc.store_cta_text);
      if (sc.bgm_mood) setDramaBgmMood(sc.bgm_mood);
      if (Array.isArray(sc.agent_logs)) setDramaAgentLogs(sc.agent_logs);
      const scList = Array.isArray(sc.scenes) ? sc.scenes : [];
      setDramaSubtitles([
        String(scList[0]?.korean_subtitle || sc.hook_0_3s || ""),
        String(scList[1]?.korean_subtitle || ""),
        String(scList[2]?.korean_subtitle || ""),
        String(scList[3]?.korean_subtitle || sc.cta_12_15s || ""),
      ]);
      setDramaDialogues([
        String(scList[0]?.dialogue || scList[0]?.korean_subtitle || ""),
        String(scList[1]?.dialogue || ""),
        String(scList[2]?.dialogue || ""),
        String(scList[3]?.dialogue || ""),
      ]);
      setNotice("에이전트 1(시나리오 PD) 기획 및 에이전트 2(품질 검수 디렉터) 심사를 통과한 18초 2막 드라마 대본·2인 대사가 준비되었습니다.");
    } catch (err: any) {
      setShortformError(err?.message || "드라마 시나리오 기획 중 오류가 발생했습니다.");
    } finally {
      setPlanningShortform(false);
    }
  };

  const handleGenerateDramaShortform = async () => {
    if (!selectedId) return;
    setGeneratingShortform(true);
    setShortformError(null);
    setErrorMsg(null);
    setNotice(
      dramaDuration >= 14
        ? "4인 AI 제작팀이 1막+2막(18초) 실사 드라마 촬영 + 2인 한국어 대사 + 피아노 BGM + 루아픽 스토어 엔딩을 마스터링 중입니다 (약 2~3분 소요)..."
        : "실제 판매 상품 이미지를 반영한 드라마 실사 영상(대사·BGM·루아픽 엔딩 포함)을 촬영 중입니다 (약 1~2분 소요)..."
    );
    try {
      const res = await api.generateDramaShortform(selectedId, {
        drama_title: dramaTitle.trim() || undefined,
        scenario_text: dramaScenario.trim() || undefined,
        store_cta_text: dramaStoreCta.trim() || undefined,
        bgm_mood: dramaBgmMood,
        duration_seconds: dramaDuration,
        aspect_ratio: dramaRatio,
        include_dialogue: false,
        include_subtitles: false,
        api_key: apiKeyOverride.trim() || undefined,
      });
      setBuilderState(res.builder_state);
      setContent((prev) =>
        prev
          ? {
              ...prev,
              detail_html: res.detail_html,
              builder_state: res.builder_state,
              shortform_script: res.shortform_script || prev.shortform_script,
            }
          : prev
      );
      const sf = res.shortform || {};
      if (sf.drama_title) setSnsTitle(sanitizeSnsTitle(sf.drama_title));
      if (sf.curiosity_line || selectedProduct?.product_name) {
        setSnsDesc(
          `${selectedProduct?.product_name || ""}\n${sf.curiosity_line ? `${sf.curiosity_line}\n\n` : ""}${sf.store_cta_text || dramaStoreCta}`
        );
      }
      if (sf.drama_title) setDramaTitle(sf.drama_title);
      if (sf.scenario_summary) setDramaScenario(sf.scenario_summary);
      if (sf.store_cta_text) setDramaStoreCta(sf.store_cta_text);
      if (Array.isArray(sf.agent_logs)) setDramaAgentLogs(sf.agent_logs);
      if (Array.isArray(sf.scenes) && sf.scenes.length >= 4) {
        setDramaSubtitles(sf.scenes.slice(0, 4).map((s: any) => String(s?.korean_subtitle || "")));
        setDramaDialogues(sf.scenes.slice(0, 4).map((s: any) => String(s?.dialogue || "")));
      }
      setNotice(
        `4인 에이전트 ${sf.duration_seconds || dramaDuration}초 드라마 실사 숏폼(대사·BGM·루아픽 엔딩) 생성 및 상세페이지 최상단 반영 완료! (${sf.engine || "AI Video"})`
      );
    } catch (err: any) {
      const msg = err?.message || "드라마 실사 숏폼 생성에 실패했습니다. 스마트스토어 라이브가 보류됩니다.";
      setShortformError(msg);
      setNotice(null);
      // Reflect FAILED status in local builderState so live-hold badge appears immediately
      setBuilderState((prev) =>
        prev
          ? {
              ...prev,
              top_shortform: {
                ...(prev.top_shortform || {}),
                status: "FAILED",
                failure_reason: msg,
              },
            }
          : prev
      );
    } finally {
      setGeneratingShortform(false);
    }
  };

  // Poll server while a background shortform generation is marked GENERATING
  useEffect(() => {
    if (!selectedId || builderState?.top_shortform?.status !== "GENERATING") return;
    const timer = window.setInterval(async () => {
      try {
        const res = await api.getContent(selectedId);
        const tsf = res.builder_state?.top_shortform;
        if (tsf?.status && tsf.status !== "GENERATING") {
          setContent(res);
          setBuilderState(res.builder_state || null);
          if (tsf.status === "COMPLETED") {
            setShortformError(null);
            setNotice(`🎬 드라마 실사 숏폼 제작 완료! (${tsf.engine || "AI 실사"})`);
          } else if (tsf.status === "FAILED") {
            setShortformError(tsf.failure_reason || "숏폼 생성 중 오류가 발생했습니다.");
          }
        }
      } catch {
        // ignore transient poll error
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [selectedId, builderState?.top_shortform?.status]);

  const handleRemasterShortform = async (targetProductId?: string) => {
    const pid = targetProductId || selectedId;
    if (!pid) return;
    setRemasteringShortform(true);
    setShortformError(null);
    setErrorMsg(null);
    setNotice(null);
    try {
      const res = await api.remasterDramaShortform(pid, {
        drama_title: dramaTitle.trim() || undefined,
        store_cta_text: dramaStoreCta.trim() || undefined,
        bgm_mood: dramaBgmMood,
        aspect_ratio: dramaRatio,
      });
      if (pid === selectedId) {
        setContent((prev) =>
          prev
            ? {
                ...prev,
                detail_html: res.detail_html,
                builder_state: res.builder_state,
                shortform_script: res.shortform_script,
              }
            : prev
        );
        setBuilderState(res.builder_state || null);
        if (Array.isArray(res.shortform?.agent_logs)) {
          setDramaAgentLogs(res.shortform.agent_logs);
        }
      }
      setNotice("🛡️ 보관된 결제 원본 클립으로 추가 AI 토큰 없이($0) MP4·GIF 재합성을 완료했습니다!");
      if (reviewModalOpen) {
        await refreshReviewList(pid);
      }
    } catch (e: any) {
      const msg = e?.message || "보관 원본 무료 재합성에 실패했습니다.";
      setShortformError(msg);
      setErrorMsg(msg);
    } finally {
      setRemasteringShortform(false);
    }
  };

  const buildCurrentReviewFallback = (): ShortformReviewItem | null => {
    if (!selectedProduct || !builderState?.top_shortform) return null;
    const tsf = builderState.top_shortform;
    if (
      !tsf.video_url &&
      !tsf.gif_url &&
      !tsf.cdn_url &&
      !tsf.has_saved_raw_clips &&
      tsf.status !== "GENERATING" &&
      tsf.status !== "FAILED"
    ) {
      return null;
    }
    return {
      product_id: selectedProduct.id,
      product_name: selectedProduct.product_name,
      supplier_product_code: selectedProduct.supplier_product_code,
      status: tsf.status || "COMPLETED",
      failure_reason: tsf.failure_reason,
      drama_title: tsf.drama_title || selectedProduct.product_name,
      curiosity_line: tsf.curiosity_line || "",
      scenario_summary: tsf.scenario_summary || "",
      store_cta_text: tsf.store_cta_text || dramaStoreCta,
      bgm_mood: tsf.bgm_mood || dramaBgmMood,
      video_url: tsf.video_url || "",
      video_local_path: tsf.video_local_path || "",
      gif_url: tsf.gif_url || "",
      cdn_url: tsf.cdn_url || "",
      first_frame_url: tsf.first_frame_url || "",
      engine: tsf.engine || "",
      duration_seconds: tsf.duration_seconds || 0,
      has_saved_raw_clips: Boolean(tsf.has_saved_raw_clips),
      raw_clip_urls: tsf.raw_clip_urls || [],
      smartstore_registered: isSmartStoreRegistered(selectedProduct),
    };
  };

  const refreshReviewList = async (preferPid?: string) => {
    setLoadingReviewList(true);
    try {
      const list = await api.getShortformReviewList();
      const curFallback = buildCurrentReviewFallback();
      const merged = [...list];
      if (curFallback && !merged.some((it) => it.product_id === curFallback.product_id)) {
        merged.unshift(curFallback);
      }
      setReviewItems(merged);
      const target =
        (preferPid && merged.find((it) => it.product_id === preferPid)?.product_id) ||
        (selectedId && merged.find((it) => it.product_id === selectedId)?.product_id) ||
        merged[0]?.product_id ||
        "";
      setReviewSelectedId(target);
    } catch {
      const curFallback = buildCurrentReviewFallback();
      if (curFallback) {
        setReviewItems([curFallback]);
        setReviewSelectedId(curFallback.product_id);
      } else {
        setReviewItems([]);
        setReviewSelectedId("");
      }
    } finally {
      setLoadingReviewList(false);
    }
  };

  const openVideoReviewModal = async (preferPid?: string) => {
    setReviewMediaTab("mp4");
    setReviewModalOpen(true);
    const curFallback = buildCurrentReviewFallback();
    if (curFallback) {
      setReviewItems((prev) =>
        prev.some((x) => x.product_id === curFallback.product_id) ? prev : [curFallback, ...prev]
      );
      setReviewSelectedId(preferPid || curFallback.product_id);
    }
    await refreshReviewList(preferPid || selectedId);
  };

  // Poll PC worker 4-channel SNS upload status while active
  useEffect(() => {
    if (!snsJobStatus?.id) return;
    if (snsJobStatus.status === "published") return;
    const timer = window.setInterval(async () => {
      try {
        const next = await pollRuahPickSnsJob(snsJobStatus.id);
        if (next) {
          setSnsJobStatus(next);
          if (next.status === "published") {
            const doneCount = Object.values(next.publishResults || {}).filter(
              (r) => r?.status === "done"
            ).length;
            setNotice(
              `루아픽 숏폼 SNS 업로드 완료 (${doneCount}/${next.selectedChannels.length || snsChannels.length}개 채널 성공)`
            );
          }
        }
      } catch {
        // ignore transient poll error
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [snsJobStatus?.id, snsJobStatus?.status, snsChannels.length]);

  const toggleSnsChannel = (ch: SnsChannelId) => {
    setSnsChannels((prev) =>
      prev.includes(ch) ? prev.filter((c) => c !== ch) : [...prev, ch]
    );
  };

  const handleUploadShortformToSns = async (publishNow: boolean) => {
    if (!selectedId || !selectedProduct) return;
    const tsf = builderState?.top_shortform as Record<string, any> | undefined;
    const videoUrl = String(tsf?.video_url || "").trim();
    const videoLocalPath = String(tsf?.video_local_path || "").trim();
    if (!videoUrl && !videoLocalPath) {
      setSnsError("먼저 위에서 [4인 에이전트 실사 드라마 생성]으로 MP4 숏폼을 생성해 주세요.");
      return;
    }
    if (!snsChannels.length) {
      setSnsError("업로드할 SNS 채널을 1개 이상 선택해 주세요.");
      return;
    }
    setSnsPublishing(true);
    setSnsError(null);
    setErrorMsg(null);
    try {
      const queued = await queueRuahPickSnsUpload({
        productId: selectedId,
        productName: selectedProduct.product_name,
        videoUrl,
        videoLocalPath,
        liveApiBase: getLiveApiBase(),
        title: snsTitle || tsf?.drama_title || selectedProduct.product_name,
        description: snsDesc,
        tags: snsTags,
        channels: snsChannels,
        publishNow,
      });
      setSnsJobStatus({
        id: queued.reviewId,
        status: queued.status,
        selectedChannels: [...snsChannels],
        publishResults: {},
      });
      setNotice(
        publishNow
          ? `🚀 루아픽 숏폼 ${snsChannels.length}개 SNS 채널 즉시 업로드 요청 완료! PC 무인 워커가 5초 내 자동 업로드를 시작합니다.`
          : `📋 워크스튜디오 최종 검수·발행실로 전송 완료! 검수실(review.html)에서 미리보기 후 발행하실 수 있습니다.`
      );
    } catch (err: any) {
      setSnsError(err?.message || "SNS 업로드 요청 중 오류가 발생했습니다.");
    } finally {
      setSnsPublishing(false);
    }
  };

  const handleSaveApiKey = (val: string) => {
    setApiKeyOverride(val);
    try {
      if (val.trim()) localStorage.setItem(API_KEY_STORAGE, val.trim());
      else localStorage.removeItem(API_KEY_STORAGE);
    } catch {
      // ignore
    }
  };

  const handleGenerate = async (dispatchWebhook = false) => {
    if (!selectedId) return;
    setGenerating(true);
    setNotice(null);
    setErrorMsg(null);
    try {
      const res = await api.generateContent(
        selectedId,
        dispatchWebhook,
        tone,
        apiKeyOverride.trim() || undefined
      );
      setContent({
        product_id: res.product_id,
        seo_title: res.seo_title,
        detail_html: res.detail_html,
        builder_state: res.builder_state,
        section_meta: res.section_meta,
        aspect_specs: res.aspect_specs,
        shortform_script: res.shortform_script,
        card_news: res.card_news,
        webhook_sent_at: res.webhook_result?.success ? new Date().toISOString() : null,
      });
      setBuilderState(res.builder_state || null);
      setNotice(
        dispatchWebhook
          ? `8섹션 상세페이지(${res.engine_mode}) 생성 + SNS 웹훅(${res.webhook_result?.mode}) 발행 완료`
          : `8섹션 상세페이지 · 15초 숏폼 · 카드뉴스 생성 완료 (${res.engine_mode})`
      );
    } catch (e: any) {
      setErrorMsg(e.message || "생성 중 오류가 발생했습니다.");
    } finally {
      setGenerating(false);
    }
  };

  const handleSaveBuilder = async (stateToSave?: BuilderState) => {
    const target = stateToSave || builderState;
    if (!selectedId || !target) return;
    setSavingBuilder(true);
    setErrorMsg(null);
    try {
      const res = await api.saveBuilderState(selectedId, target);
      setContent((prev) =>
        prev
          ? {
              ...prev,
              seo_title: res.seo_title,
              detail_html: res.detail_html,
              builder_state: res.builder_state,
            }
          : prev
      );
      setBuilderState(res.builder_state);
      setNotice("8섹션 구조 및 수정 내용을 저장하고 860px HTML에 즉시 반영했습니다.");
    } catch (e: any) {
      setErrorMsg(e.message || "저장 중 오류가 발생했습니다.");
    } finally {
      setSavingBuilder(false);
    }
  };

  const handleComposeCutout = async (sectionKey = "process") => {
    if (!selectedId) return;
    setCompositing(true);
    setErrorMsg(null);
    setNotice(null);
    try {
      const ratio = builderState?.sections?.[sectionKey]?.aspectRatio || "4:3";
      const res = await api.composeCutoutImage(selectedId, {
        section_key: sectionKey,
        aspect_ratio: ratio,
      });
      setContent((prev) =>
        prev
          ? { ...prev, detail_html: res.detail_html, builder_state: res.builder_state }
          : prev
      );
      setBuilderState(res.builder_state);
      setNotice(
        `여백 자동 감지·누끼 추출 및 스튜디오 배경 합성을 완료했습니다 (${res.width}×${res.height} · ${
          res.cutout_applied ? "누끼 적용" : "클린 프레임 적용"
        }).`
      );
    } catch (e: any) {
      setErrorMsg(e.message || "누끼·배경 합성에 실패했습니다.");
    } finally {
      setCompositing(false);
    }
  };

  const handleGenerateSectionPhoto = async (
    secKey: string,
    silent = false
  ): Promise<{ ok: boolean; error?: string }> => {
    if (!selectedId || !builderState) return { ok: false, error: "상품이 선택되지 않았습니다." };
    const sec = builderState.sections[secKey];
    if (!sec) return { ok: false, error: "섹션을 찾을 수 없습니다." };
    setGeneratingSec(secKey);
    if (!silent) {
      setErrorMsg(null);
      setNotice(null);
    }
    try {
      const res = await api.generateSectionImage(selectedId, {
        section_key: secKey,
        prompt: sec.imagePrompt,
        aspect_ratio: sec.aspectRatio || sectionMeta[secKey]?.defaultRatio || "4:3",
        api_key: apiKeyOverride.trim() || undefined,
      });
      setContent((prev) =>
        prev
          ? { ...prev, detail_html: res.detail_html, builder_state: res.builder_state }
          : prev
      );
      setBuilderState(res.builder_state);
      if (!silent) {
        setNotice(
          `[${sectionMeta[secKey]?.num} ${sectionMeta[secKey]?.name}] 860px 실사 이미지 생성 완료 (${res.model})`
        );
      }
      return { ok: true };
    } catch (e: any) {
      const msg = e?.message || "알 수 없는 오류";
      if (!silent) {
        setErrorMsg(`[${sectionMeta[secKey]?.name}] ${msg}`);
      }
      return { ok: false, error: msg };
    } finally {
      setGeneratingSec(null);
    }
  };

  const handleBatchGenerateImages = async (forceAll = false) => {
    if (!selectedId || !builderState) return;
    setBatchGenerating(true);
    setErrorMsg(null);
    setNotice(null);

    const targets = builderState.sectionOrder.filter((key) => {
      const sec = builderState.sections[key];
      const meta = sectionMeta[key];
      if (!sec?.enabled || !meta?.needsImage || sec.imageMode === "none") return false;
      return forceAll ? true : !sec.generatedImage;
    });

    if (targets.length === 0) {
      setNotice("이미 모든 주요 섹션에 실사 이미지가 배치되어 있습니다. [전체 6컷 새 화보 재생성]을 눌러보세요.");
      setBatchGenerating(false);
      return;
    }

    let okCount = 0;
    let failCount = 0;
    for (const key of targets) {
      const res = await handleGenerateSectionPhoto(key, true);
      if (res.ok) okCount++;
      else {
        failCount++;
        if (okCount === 0) {
          setErrorMsg(
            res.error ||
              "실사 이미지 생성 API 호출에 실패했습니다. 상단 [AI 키 설정]에서 OpenRouter 토큰(sk-or-v1-...) 또는 Gemini 키를 입력하거나 서버 .env(OPENROUTER_API_KEY) 설정을 확인해 주세요."
          );
          break;
        }
      }
    }
    if (okCount > 0) {
      setNotice(
        failCount === 0
          ? `${okCount}개 섹션의 860px 실사 이미지를 일괄 생성했습니다.`
          : `${okCount}개 생성 완료 · ${failCount}개 실패`
      );
    }
    setBatchGenerating(false);
  };

  const handleDownloadPng = async () => {
    if (!selectedProduct || !builderState) return;
    setExportingPng(true);
    setErrorMsg(null);
    try {
      await downloadDetailPagePng(selectedProduct, builderState);
      setNotice("860px 통이미지 상세페이지 PNG 파일 저장을 완료했습니다.");
    } catch (e: any) {
      setErrorMsg(e.message || "PNG 생성 중 오류가 발생했습니다.");
    } finally {
      setExportingPng(false);
    }
  };

  const handlePublishNaver = async () => {
    if (!selectedId || !content) return;
    setPublishingNaver(true);
    setErrorMsg(null);
    setNotice(null);
    try {
      const res = await api.publishToNaverSmartStore(selectedId, { display_status: "ON" });
      setNaverPublishResult(res);
      setNotice(
        `네이버 스마트스토어 등록 완료! 원상품번호 ${res.origin_product_no} · 채널상품번호 ${res.smartstore_channel_product_no} (${res.uploaded_images_count}장 CDN 업로드)`
      );
      // Reload products so the newly published item is automatically hidden from the unregistered selector
      try {
        const refreshed = await api.getProducts();
        setProducts(refreshed);
        if (!showRegistered) {
          const nextPending = refreshed.find((p) => !isSmartStoreRegistered(p));
          setSelectedId(nextPending ? nextPending.id : "");
        }
      } catch {
        // ignore refresh error
      }
    } catch (e: any) {
      setErrorMsg(e.message || "네이버 스마트스토어 상품 등록 중 오류가 발생했습니다.");
    } finally {
      setPublishingNaver(false);
    }
  };

  const handleCopyHtml = async () => {
    if (!content) return;
    await navigator.clipboard.writeText(content.detail_html);
    setNotice("860px 8섹션 상세페이지 HTML 코드가 클립보드에 복사되었습니다.");
  };

  const updateSectionField = (secKey: string, field: string, value: any) => {
    if (!builderState) return;
    setBuilderState({
      ...builderState,
      sections: {
        ...builderState.sections,
        [secKey]: {
          ...builderState.sections[secKey],
          [field]: value,
        },
      },
    });
  };

  const moveSection = (secKey: string, dir: -1 | 1) => {
    if (!builderState) return;
    const order = [...builderState.sectionOrder];
    const idx = order.indexOf(secKey);
    const targetIdx = idx + dir;
    if (targetIdx < 0 || targetIdx >= order.length) return;
    [order[idx], order[targetIdx]] = [order[targetIdx], order[idx]];
    const next = { ...builderState, sectionOrder: order };
    setBuilderState(next);
    handleSaveBuilder(next);
  };

  const toggleSection = (secKey: string, enabled: boolean) => {
    if (!builderState) return;
    const next: BuilderState = {
      ...builderState,
      sections: {
        ...builderState.sections,
        [secKey]: { ...builderState.sections[secKey], enabled },
      },
    };
    setBuilderState(next);
    handleSaveBuilder(next);
  };

  const hideSectionImage = (secKey: string) => {
    if (!builderState) return;
    const next: BuilderState = {
      ...builderState,
      sections: {
        ...builderState.sections,
        [secKey]: { ...builderState.sections[secKey], imageMode: "none" },
      },
    };
    setBuilderState(next);
    handleSaveBuilder(next);
  };

  const activeSecCount = builderState
    ? builderState.sectionOrder.filter((k) => builderState.sections[k]?.enabled).length
    : 0;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full bg-blue-50 border border-blue-200 text-blue-700 text-[11px] font-bold mb-1.5">
            루아 8섹션 상세페이지 엔진 통합 · 860px 규격
          </div>
          <h1 className="text-2xl font-bold text-slate-900">
            8섹션 상세페이지 · 실사 생성 스튜디오
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            웹서치·비전 분석 기반 8섹션 자동 설계, Nano Banana 2.1 실사 생성, 자동 누끼·스튜디오 배경 합성, 860px PNG 저장 및 사방넷·플렉스지 일괄 엑셀 내보내기
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handlePublishNaver}
            disabled={
              publishingNaver ||
              !content ||
              generatingShortform ||
              builderState?.top_shortform?.status === "FAILED"
            }
            title={
              builderState?.top_shortform?.status === "FAILED"
                ? "숏폼 생성 실패로 스마트스토어 라이브가 보류되었습니다."
                : "상세페이지와 상단 드라마 숏폼을 네이버 스마트스토어에 등록"
            }
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#03C75A] text-white text-xs font-bold hover:bg-[#02b351] disabled:opacity-50 shadow-sm"
          >
            <Send className="w-3.5 h-3.5" />
            <span>
              {publishingNaver
                ? "스마트스토어 등록 중..."
                : builderState?.top_shortform?.status === "FAILED"
                  ? "숏폼 실패 · 라이브 보류"
                  : "네이버 스마트스토어 등록"}
            </span>
          </button>
          <button
            onClick={() => setShowKeyInput((v) => !v)}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-300 bg-white text-slate-700 text-xs font-semibold hover:bg-slate-50"
          >
            <KeyRound className="w-3.5 h-3.5 text-amber-600" />
            <span>
              {apiKeyOverride
                ? apiKeyOverride.trim().toLowerCase().startsWith("sk-or-")
                  ? "OpenRouter 키 적용됨"
                  : "Gemini 키 적용됨"
                : "AI 키 설정 (OpenRouter)"}
            </span>
          </button>
          <button
            onClick={handleDownloadPng}
            disabled={exportingPng || !builderState}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-600 text-white text-xs font-semibold hover:bg-teal-700 disabled:opacity-50 shadow-sm"
          >
            <ImageDown className="w-4 h-4" />
            <span>{exportingPng ? "PNG 렌더링 중..." : "860px PNG 저장"}</span>
          </button>
          <a
            href={api.getExcelExportUrl("SABANGNET")}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 shadow-sm"
          >
            <Download className="w-4 h-4" /> 사방넷 엑셀
          </a>
          <a
            href={api.getExcelExportUrl("FLEXG")}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800 shadow-sm"
          >
            <Download className="w-4 h-4" /> 플렉스지 엑셀
          </a>
        </div>
      </div>

      {/* Optional OpenRouter / Gemini API Key Override Bar */}
      {showKeyInput && (
        <div className="bg-amber-50/70 border border-amber-200 rounded-2xl p-4 flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
          <div className="flex-1">
            <div className="text-xs font-bold text-amber-900 mb-1 flex flex-wrap items-center gap-2">
              <span>OpenRouter / Gemini API 키 설정 (비워두면 서버 .env의 OPENROUTER_API_KEY 또는 GEMINI_API_KEY 사용)</span>
              {apiKeyOverride.trim().toLowerCase().startsWith("sk-or-") && (
                <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[10px] font-bold">
                  OpenRouter 자동 인식됨
                </span>
              )}
            </div>
            <input
              type="password"
              value={apiKeyOverride}
              onChange={(e) => handleSaveApiKey(e.target.value)}
              placeholder="sk-or-v1-... (OpenRouter 토큰) 또는 AIza... (Google AI Studio 키)"
              className="w-full px-3 py-2 rounded-lg border border-amber-300 bg-white text-xs"
            />
          </div>
          <div className="flex items-center gap-2">
            {apiKeyOverride && (
              <button
                onClick={() => handleSaveApiKey("")}
                className="px-3 py-2 rounded-lg border border-amber-400 bg-white text-amber-800 text-xs font-semibold hover:bg-amber-100 whitespace-nowrap"
              >
                초기화 (서버 .env 키 사용)
              </button>
            )}
            <button
              onClick={() => setShowKeyInput(false)}
              className="px-4 py-2 rounded-lg bg-amber-600 text-white text-xs font-semibold hover:bg-amber-700"
            >
              닫기
            </button>
          </div>
        </div>
      )}

      {/* Product Selector, Tone & One-Click Automation Bar */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex flex-col lg:flex-row items-stretch lg:items-center gap-3">
          <select
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            className="px-3.5 py-2.5 rounded-xl border border-slate-300 bg-white text-sm font-medium flex-1"
          >
            {visibleProducts.length === 0 ? (
              <option value="">
                미등록 상품이 없습니다 (스마트스토어 등록 완료 {registeredCount}건 숨김 중)
              </option>
            ) : (
              visibleProducts.map((p) => (
                <option key={p.id} value={p.id}>
                  {isSmartStoreRegistered(p) ? "[등록완료] " : ""}
                  [{p.supplier_name}] {p.product_name} (단품 {p.hook_option_price.toLocaleString()}원 / 1+1 {p.main_option_price.toLocaleString()}원)
                </option>
              ))
            )}
          </select>

          {registeredCount > 0 && (
            <label className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-slate-50 text-xs font-semibold text-slate-600 cursor-pointer whitespace-nowrap select-none">
              <input
                type="checkbox"
                checked={!showRegistered}
                onChange={(e) => setShowRegistered(!e.target.checked)}
                className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
              />
              <span>등록완료 숨김 ({registeredCount}건)</span>
            </label>
          )}

          <div className="flex items-center gap-1.5 bg-slate-100 p-1 rounded-xl">
            {(
              [
                { id: "brand", label: "단독 브랜드" },
                { id: "premium", label: "프리미엄 선물" },
                { id: "deal", label: "1+1 특가" },
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                onClick={() => setTone(t.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold whitespace-nowrap transition-colors ${
                  tone === t.id
                    ? "bg-white text-slate-900 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-100">
          <button
            onClick={() => handleGenerate(false)}
            disabled={generating || !selectedId}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-blue-600 text-white text-xs font-semibold hover:bg-blue-700 disabled:opacity-50"
          >
            <Sparkles className="w-4 h-4" />
            <span>{generating ? "8섹션 자동 구성 중..." : "8섹션 AI 자동 구성"}</span>
          </button>

          <button
            onClick={() => handleComposeCutout("process")}
            disabled={compositing || !selectedId || !builderState}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-emerald-50 text-emerald-800 border border-emerald-200 text-xs font-semibold hover:bg-emerald-100 disabled:opacity-50"
          >
            <Scissors className="w-4 h-4" />
            <span>{compositing ? "누끼·배경 합성 중..." : "여백제거 · 누끼 배경합성"}</span>
          </button>

          <button
            onClick={() => handleBatchGenerateImages(false)}
            disabled={batchGenerating || !selectedId || !builderState}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-violet-600 text-white text-xs font-semibold hover:bg-violet-700 disabled:opacity-50"
          >
            <Wand2 className="w-4 h-4" />
            <span>{batchGenerating ? "실사 일괄 생성 중..." : "빈 섹션 실사 일괄 생성"}</span>
          </button>

          <button
            onClick={() => handleBatchGenerateImages(true)}
            disabled={batchGenerating || !selectedId || !builderState}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-rose-600 text-white text-xs font-semibold hover:bg-rose-700 disabled:opacity-50"
          >
            <Sparkles className="w-4 h-4" />
            <span>{batchGenerating ? "화보 재생성 중..." : "전체 6컷 새 화보 재생성"}</span>
          </button>

          <button
            type="button"
            onClick={() => {
              snsSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
            }}
            disabled={!selectedId}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50 ml-auto"
          >
            <Send className="w-4 h-4" />
            <span>
              {builderState?.top_shortform?.video_url
                ? "SNS 4채널 업로드"
                : "숏폼·SNS 업로드로 이동"}
            </span>
          </button>
        </div>
      </div>

      {naverPublishResult && (
        <div className="px-4 py-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 text-xs flex flex-wrap items-center justify-between gap-2">
          <div>
            <span className="font-bold">네이버 스마트스토어 등록 완료</span> · 원상품번호{" "}
            <span className="font-mono font-bold">{naverPublishResult.origin_product_no}</span> ·
            카테고리 <span className="font-semibold">{naverPublishResult.category_name}</span> ·
            이미지 {naverPublishResult.uploaded_images_count}장 CDN 반영
          </div>
          {naverPublishResult.seller_center_url && (
            <a
              href={naverPublishResult.seller_center_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700"
            >
              <span>스마트스토어 센터에서 확인</span>
              <ExternalLink className="w-3 h-3" />
            </a>
          )}
        </div>
      )}
      {notice && (
        <div className="px-4 py-3 rounded-xl bg-blue-50 border border-blue-200 text-blue-800 text-xs font-semibold">
          {notice}
        </div>
      )}
      {errorMsg && (
        <div className="px-4 py-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs font-semibold">
          {errorMsg}
        </div>
      )}

      {content ? (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
          {/* Left 8 Cols: Preview & 8-Section Interactive Editor */}
          <div className="xl:col-span-8 bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden flex flex-col">
            <div className="px-5 py-3.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 bg-slate-50/70">
              <div className="flex items-center gap-1.5 bg-slate-200/70 p-1 rounded-xl">
                <button
                  onClick={() => setActiveTab("preview")}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                    activeTab === "preview"
                      ? "bg-white text-blue-700 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <LayoutTemplate className="w-3.5 h-3.5" />
                  <span>860px 미리보기</span>
                </button>
                <button
                  onClick={() => setActiveTab("sections")}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                    activeTab === "sections"
                      ? "bg-white text-blue-700 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Layers className="w-3.5 h-3.5" />
                  <span>8섹션 구조 · 실사 편집 ({activeSecCount}/8)</span>
                </button>
              </div>

              <div className="flex items-center gap-2">
                {activeTab === "preview" && (
                  <button
                    onClick={() => {
                      const next = !previewExpanded;
                      setPreviewExpanded(next);
                      if (next) setTimeout(measureIframeHeight, 60);
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold hover:bg-slate-50"
                  >
                    {previewExpanded ? (
                      <>
                        <Minimize2 className="w-3.5 h-3.5" /> 카드 높이 맞추기
                      </>
                    ) : (
                      <>
                        <Maximize2 className="w-3.5 h-3.5" /> 전체 펼치기
                      </>
                    )}
                  </button>
                )}
                {activeTab === "sections" && builderState && (
                  <button
                    onClick={() => handleSaveBuilder()}
                    disabled={savingBuilder}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold hover:bg-blue-700 disabled:opacity-50"
                  >
                    <Save className="w-3.5 h-3.5" />
                    <span>{savingBuilder ? "저장 중..." : "편집 저장 · HTML 반영"}</span>
                  </button>
                )}
                <button
                  onClick={handleCopyHtml}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold hover:bg-slate-50"
                >
                  <Copy className="w-3.5 h-3.5" /> HTML 복사
                </button>
              </div>
            </div>

            {activeTab === "preview" ? (
              <iframe
                ref={iframeRef}
                title="8-Section Detail Page Preview"
                srcDoc={content.detail_html}
                onLoad={measureIframeHeight}
                style={previewExpanded ? { height: `${iframeAutoHeight}px` } : undefined}
                className={
                  previewExpanded
                    ? "w-full border-0 bg-slate-50"
                    : "w-full flex-1 min-h-[1080px] border-0 bg-slate-50"
                }
              />
            ) : builderState ? (
              <div className="p-5 space-y-4 flex-1 min-h-[1080px] overflow-y-auto bg-slate-50/40">
                {/* SEO Title Edit */}
                <div className="bg-white rounded-xl border border-slate-200 p-4">
                  <label className="block text-[11px] font-bold text-slate-500 mb-1">
                    SEO 최적화 상품명 (스마트스토어 · 쿠팡 · 사방넷 전송용)
                  </label>
                  <input
                    type="text"
                    value={builderState.seo_title || ""}
                    onChange={(e) =>
                      setBuilderState({ ...builderState, seo_title: e.target.value })
                    }
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm font-semibold text-slate-900"
                  />
                </div>

                {/* 8 Section Cards */}
                {builderState.sectionOrder.map((key, idx) => {
                  const sec = builderState.sections[key];
                  const meta = sectionMeta[key] || FALLBACK_SECTION_META[key];
                  if (!sec || !meta) return null;
                  const imgSrc =
                    sec.imageMode === "none"
                      ? ""
                      : sec.generatedImage ||
                        (key === "hero"
                          ? builderState.cutout_image || builderState.hero_source_image || ""
                          : "");
                  const isBusy = generatingSec === key;

                  return (
                    <div
                      key={key}
                      className={`rounded-xl border p-4 space-y-3 transition-opacity ${
                        sec.enabled
                          ? "bg-white border-slate-200 shadow-2xs"
                          : "bg-slate-50 border-dashed border-slate-300 opacity-60"
                      }`}
                    >
                      {/* Section Card Header */}
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="px-2 py-0.5 rounded bg-blue-50 text-blue-700 font-mono text-[11px] font-bold">
                            0{idx + 1}
                          </span>
                          <span className="font-bold text-sm text-slate-900">{meta.name}</span>
                          <span className="text-[11px] text-slate-400">· {meta.photoRole}</span>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            onClick={() => moveSection(key, -1)}
                            disabled={idx === 0}
                            className="p-1.5 rounded-lg border border-slate-200 hover:bg-slate-100 disabled:opacity-30"
                            title="위로 이동"
                          >
                            <ArrowUp className="w-3.5 h-3.5" />
                          </button>
                          <button
                            onClick={() => moveSection(key, 1)}
                            disabled={idx === builderState.sectionOrder.length - 1}
                            className="p-1.5 rounded-lg border border-slate-200 hover:bg-slate-100 disabled:opacity-30"
                            title="아래로 이동"
                          >
                            <ArrowDown className="w-3.5 h-3.5" />
                          </button>
                          <label className="inline-flex items-center gap-1.5 ml-2 text-xs font-semibold text-slate-600 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={Boolean(sec.enabled)}
                              onChange={(e) => toggleSection(key, e.target.checked)}
                              className="rounded border-slate-300 text-blue-600"
                            />
                            표시
                          </label>
                        </div>
                      </div>

                      {/* Key Copy Inputs */}
                      <div className="grid grid-cols-1 gap-2">
                        {sec.title !== undefined && (
                          <input
                            type="text"
                            value={sec.title || ""}
                            onChange={(e) => updateSectionField(key, "title", e.target.value)}
                            placeholder="섹션 헤드라인"
                            className="w-full px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-semibold text-slate-900"
                          />
                        )}
                        {sec.subtitle !== undefined && (
                          <textarea
                            rows={2}
                            value={sec.subtitle || ""}
                            onChange={(e) => updateSectionField(key, "subtitle", e.target.value)}
                            placeholder="서브 카피"
                            className="w-full px-3 py-1.5 rounded-lg border border-slate-200 text-xs text-slate-700"
                          />
                        )}
                        {sec.mdComment !== undefined && (
                          <textarea
                            rows={2}
                            value={sec.mdComment || ""}
                            onChange={(e) => updateSectionField(key, "mdComment", e.target.value)}
                            placeholder="MD 감성 코멘트 (손글씨체 노출)"
                            className="w-full px-3 py-1.5 rounded-lg border border-amber-200 bg-amber-50/30 text-xs text-slate-700"
                          />
                        )}
                        {sec.solution !== undefined && (
                          <textarea
                            rows={2}
                            value={sec.solution || ""}
                            onChange={(e) => updateSectionField(key, "solution", e.target.value)}
                            placeholder="해결 제안 카피"
                            className="w-full px-3 py-1.5 rounded-lg border border-slate-200 text-xs text-slate-700"
                          />
                        )}
                        {sec.body !== undefined && (
                          <textarea
                            rows={2}
                            value={sec.body || ""}
                            onChange={(e) => updateSectionField(key, "body", e.target.value)}
                            placeholder="상세 스토리 본문"
                            className="w-full px-3 py-1.5 rounded-lg border border-slate-200 text-xs text-slate-700"
                          />
                        )}
                      </div>

                      {/* Per-Section Real Photo Control Bar (Ported from Ruah Studio) */}
                      <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2.5 min-w-0">
                            {imgSrc ? (
                              <img
                                src={imgSrc}
                                alt={meta.name}
                                className="w-16 h-12 rounded-lg object-cover border border-slate-200 shrink-0"
                              />
                            ) : (
                              <div className="w-16 h-12 rounded-lg bg-slate-200/70 flex items-center justify-center text-slate-400 shrink-0">
                                <Camera className="w-4 h-4" />
                              </div>
                            )}
                            <div className="min-w-0">
                              <div className="text-xs font-bold text-slate-800">
                                {meta.photoRole} (텍스트 없는 순수 실사)
                              </div>
                              <div className="text-[11px] text-slate-500 truncate">
                                {imgSrc
                                  ? `배치됨 · ${imgSrc}`
                                  : "미생성 — 아래 프롬프트로 860px 실사 이미지 생성"}
                              </div>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                            <select
                              value={sec.aspectRatio || meta.defaultRatio}
                              onChange={(e) =>
                                updateSectionField(key, "aspectRatio", e.target.value)
                              }
                              className="px-2 py-1 rounded-lg border border-slate-300 bg-white text-[11px] font-semibold"
                            >
                              {Object.entries(aspectSpecs).map(([rk, rv]) => (
                                <option key={rk} value={rk}>
                                  {rv.label}
                                </option>
                              ))}
                            </select>

                            <button
                              onClick={() => handleGenerateSectionPhoto(key, false)}
                              disabled={isBusy}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-teal-600 text-white text-[11px] font-semibold hover:bg-teal-700 disabled:opacity-50"
                            >
                              <Camera className="w-3.5 h-3.5" />
                              <span>{isBusy ? "생성 중..." : imgSrc ? "실사 재생성" : "실사 생성"}</span>
                            </button>

                            <button
                              onClick={() => handleComposeCutout(key)}
                              disabled={compositing}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-50 text-emerald-800 border border-emerald-200 text-[11px] font-semibold hover:bg-emerald-100 disabled:opacity-50"
                              title="원본 상품 사진 여백 제거 + 누끼 배경 합성"
                            >
                              <Scissors className="w-3 h-3" />
                              <span>누끼합성</span>
                            </button>

                            {imgSrc && (
                              <button
                                onClick={() => hideSectionImage(key)}
                                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-slate-300 bg-white text-slate-500 hover:text-rose-600 text-[11px] font-semibold"
                              >
                                <EyeOff className="w-3 h-3" />
                                <span>숨김</span>
                              </button>
                            )}
                          </div>
                        </div>

                        <input
                          type="text"
                          value={sec.imagePrompt || ""}
                          onChange={(e) => updateSectionField(key, "imagePrompt", e.target.value)}
                          placeholder="생성할 실사 사진 장면 묘사 (배경, 조명, 모델 착용 모습 등)"
                          className="w-full px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-[11px] text-slate-600"
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* Right 4 Cols: AI Insight + 15s Shortform Script + Card News */}
          <div className="xl:col-span-4 space-y-5">
            {builderState?.insight && (
              <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="font-bold text-sm text-slate-900">
                    AI 웹서치 · 8섹션 기획 인사이트
                  </div>
                  <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[10px] font-bold">
                    {builderState.insight.engineMode || "8STEP"}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
                  <div className="text-xs font-bold text-slate-800">
                    {builderState.insight.certTitle}
                  </div>
                  <p className="text-xs text-slate-600 leading-relaxed">
                    {builderState.insight.certBody}
                  </p>
                </div>
                {builderState.insight.keywords?.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {builderState.insight.keywords.map((kw, i) => (
                      <span
                        key={i}
                        className="px-2.5 py-1 rounded-full bg-blue-50 text-blue-700 text-[11px] font-semibold"
                      >
                        #{kw}
                      </span>
                    ))}
                  </div>
                )}
                {builderState.insight.sources?.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {builderState.insight.sources.map((src, i) => (
                      <a
                        key={i}
                        href={src.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-teal-700 hover:border-teal-400 max-w-[200px] truncate"
                      >
                        <ExternalLink className="w-3 h-3 shrink-0" />
                        <span className="truncate">{src.title}</span>
                      </a>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-bold text-sm text-slate-900">
                  <Film className="w-4 h-4 text-indigo-600" />
                  <span>드라마형 실사 숏폼 스튜디오 (상세페이지 상단 반영)</span>
                </div>
                {builderState?.top_shortform?.cdn_url ? (
                  <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px] font-bold">
                    네이버 CDN 상단 영구 유지
                  </span>
                ) : builderState?.top_shortform?.video_url ? (
                  <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200 text-[10px] font-bold">
                    실사 MP4 생성 완료 · 상단 적용됨
                  </span>
                ) : null}
              </div>

              {/* Active background generation notice (survives page navigation!) */}
              {builderState?.top_shortform?.status === "GENERATING" && !generatingShortform && (
                <div className="rounded-xl bg-indigo-50 border border-indigo-200 p-3 text-xs text-indigo-900 flex items-center justify-between gap-2">
                  <div className="space-y-0.5">
                    <div className="font-bold flex items-center gap-1.5">
                      <RefreshCw className="w-3.5 h-3.5 animate-spin text-indigo-600" />
                      <span>백그라운드에서 4인 에이전트 실사 드라마 제작 진행 중...</span>
                    </div>
                    <div className="text-[11px] text-indigo-700">
                      다른 페이지로 이동해도 서버 작업은 멈추지 않으며, 완료 시 자동으로 영상이 표시됩니다.
                    </div>
                  </div>
                </div>
              )}

              {/* Shortform failure -> SmartStore live hold banner + $0 Raw-Clip Recovery */}
              {(shortformError || builderState?.top_shortform?.status === "FAILED") && (
                <div className="rounded-xl bg-rose-50 border border-rose-200 p-3 text-xs text-rose-800 space-y-2">
                  <div className="font-bold text-rose-700">
                    숏폼 생성 실패 — 스마트스토어 라이브 자동 보류됨
                  </div>
                  <div className="leading-relaxed">
                    {shortformError || builderState?.top_shortform?.failure_reason}
                  </div>
                  {builderState?.top_shortform?.has_saved_raw_clips && (
                    <div className="pt-1 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => handleRemasterShortform(selectedId)}
                        disabled={remasteringShortform || generatingShortform}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-[11px] font-bold hover:bg-emerald-700 disabled:opacity-50 shadow-xs"
                      >
                        <ShieldCheck className="w-3.5 h-3.5" />
                        <span>
                          {remasteringShortform
                            ? "원본 클립 무료 재합성 중..."
                            : "보관된 결제 원본으로 무료 재합성 ($0)"}
                        </span>
                      </button>
                      <span className="text-[10px] text-emerald-800 font-semibold">
                        결제 완료된 원본 클립이 안전 보관되어 추가 토큰이 들지 않습니다.
                      </span>
                    </div>
                  )}
                </div>
              )}

              {/* Generated Live-Action Drama Video Preview */}
              {builderState?.top_shortform &&
                (builderState.top_shortform.video_url ||
                  builderState.top_shortform.cdn_url ||
                  builderState.top_shortform.gif_url) && (
                  <div className="rounded-xl bg-slate-950 p-3 text-center space-y-2 border border-slate-800">
                    {builderState.top_shortform.drama_title && (
                      <div className="text-xs font-bold text-amber-300">
                        🎬 {builderState.top_shortform.drama_title}
                      </div>
                    )}
                    {builderState.top_shortform.curiosity_line && (
                      <div className="text-[11px] text-slate-300">
                        {builderState.top_shortform.curiosity_line}
                      </div>
                    )}
                    {builderState.top_shortform.video_url ? (
                      <video
                        key={builderState.top_shortform.video_url}
                        src={builderState.top_shortform.video_url}
                        poster={
                          builderState.top_shortform.first_frame_url ||
                          builderState.top_shortform.cdn_url ||
                          builderState.top_shortform.gif_url ||
                          undefined
                        }
                        controls
                        loop
                        playsInline
                        className="w-full max-h-96 rounded-lg mx-auto bg-black"
                      />
                    ) : (
                      <img
                        src={
                          builderState.top_shortform.cdn_url ||
                          builderState.top_shortform.gif_url
                        }
                        alt="상세페이지 상단 드라마 숏폼"
                        className="w-full max-h-72 object-contain rounded-lg mx-auto"
                      />
                    )}
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-slate-400">
                      <span>엔진: {builderState.top_shortform.engine || "AI 실사 영상"}</span>
                      {builderState.top_shortform.video_url && (
                        <a
                          href={builderState.top_shortform.video_url}
                          download
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-white hover:bg-slate-700 font-semibold"
                        >
                          <Download className="w-3 h-3" /> MP4 다운로드
                        </a>
                      )}
                    </div>
                  </div>
                )}

              {/* 4-Channel SNS Auto-Upload Box (YouTube · Instagram · TikTok · Facebook) */}
              <div
                ref={snsSectionRef}
                className="rounded-xl bg-gradient-to-br from-indigo-50/80 via-white to-sky-50/70 border border-indigo-200 p-3.5 space-y-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-bold text-indigo-950">
                    <Send className="w-3.5 h-3.5 text-indigo-600" />
                    <span>4채널 SNS 자동 업로드 (YouTube · Instagram · TikTok · Facebook)</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => openVideoReviewModal(selectedId)}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white border border-indigo-200 text-[11px] font-bold text-indigo-700 hover:bg-indigo-50 shadow-2xs"
                  >
                    <Play className="w-3 h-3" />
                    <span>영상 검수실 · 발행 이력</span>
                  </button>
                </div>

                {/* Channel Toggles */}
                <div className="flex flex-wrap gap-1.5">
                  {SNS_CHANNELS.map((ch) => {
                    const active = snsChannels.includes(ch.id);
                    return (
                      <button
                        key={ch.id}
                        type="button"
                        onClick={() => toggleSnsChannel(ch.id)}
                        className={`px-2.5 py-1.5 rounded-lg border text-[11px] font-bold transition-all ${
                          active
                            ? `${ch.badgeClass} shadow-xs ring-1 ring-indigo-300`
                            : "bg-white text-slate-400 border-slate-200 hover:text-slate-600"
                        }`}
                      >
                        {active ? "✓ " : "+ "}
                        {ch.label}
                      </button>
                    );
                  })}
                </div>

                {/* Title, Description, Hashtags */}
                <div className="space-y-2">
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                      업로드 제목 (#Shorts/#쇼츠 자동 제외)
                    </label>
                    <input
                      type="text"
                      value={snsTitle}
                      onChange={(e) => setSnsTitle(e.target.value)}
                      placeholder="예: 새벽 3시, 불 안 켜고도 집안이 아늑해진 이유"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                      본문 설명 · 구매 링크
                    </label>
                    <textarea
                      rows={2}
                      value={snsDesc}
                      onChange={(e) => setSnsDesc(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs leading-relaxed"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                      해시태그
                    </label>
                    <input
                      type="text"
                      value={snsTags}
                      onChange={(e) => setSnsTags(e.target.value)}
                      placeholder="#루아픽 #생활꿀템 #자취필수템"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs"
                    />
                  </div>
                </div>

                {snsError && (
                  <div className="rounded-lg bg-rose-50 border border-rose-200 px-2.5 py-2 text-[11px] text-rose-700 font-semibold">
                    {snsError}
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleUploadShortformToSns(true)}
                    disabled={
                      snsPublishing ||
                      !snsChannels.length ||
                      !(builderState?.top_shortform?.video_url || (builderState?.top_shortform as any)?.video_local_path)
                    }
                    className="flex-1 inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 text-white text-xs font-bold hover:from-emerald-700 hover:to-teal-700 disabled:opacity-50 shadow-sm"
                  >
                    <Send className="w-3.5 h-3.5" />
                    <span>
                      {snsPublishing
                        ? "업로드 큐 전송 중..."
                        : `선택 ${snsChannels.length}개 SNS 채널 즉시 업로드`}
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => openVideoReviewModal(selectedId)}
                    className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-white border border-indigo-200 text-indigo-700 text-xs font-bold hover:bg-indigo-50"
                  >
                    <Play className="w-3.5 h-3.5" />
                    <span>영상 검수실 바로 열기</span>
                  </button>
                </div>

                {!(builderState?.top_shortform?.video_url || (builderState?.top_shortform as any)?.video_local_path) && (
                  <div className="text-[11px] text-slate-500">
                    ※ 아래 [4인 에이전트 실사 드라마 생성] 버튼으로 MP4 숏폼을 먼저 생성하면 4채널 SNS 업로드 버튼이 활성화됩니다.
                  </div>
                )}

                {/* Live Per-Channel Upload Status */}
                {snsJobStatus && (
                  <div className="rounded-lg bg-white border border-indigo-200 p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-bold text-indigo-900">
                        실시간 업로드 현황 ({snsJobStatus.status === "published" ? "발행 완료" : snsJobStatus.status === "publishing" ? "PC 워커 업로드 중…" : snsJobStatus.status === "approved" ? "PC 워커 대기 중 (5초 내 시작)" : "검수실 등록됨"})
                      </span>
                      <span className="text-slate-400 font-mono text-[10px]">
                        {snsJobStatus.publishedLabel || snsJobStatus.updatedLabel || ""}
                      </span>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      {(snsJobStatus.selectedChannels.length ? snsJobStatus.selectedChannels : snsChannels).map((chId) => {
                        const info = SNS_CHANNELS.find((c) => c.id === chId);
                        const r = snsJobStatus.publishResults?.[chId];
                        const st = r?.status || (snsJobStatus.status === "pending_review" ? "waiting" : "queued");
                        return (
                          <div
                            key={chId}
                            className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 flex items-center justify-between gap-1 text-[11px]"
                          >
                            <span className="font-semibold text-slate-700 truncate">
                              {info?.shortLabel || chId}
                            </span>
                            {st === "done" ? (
                              r?.url ? (
                                <a
                                  href={r.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-emerald-700 font-bold hover:underline shrink-0"
                                >
                                  ✅ 보기 ↗
                                </a>
                              ) : (
                                <span className="text-emerald-700 font-bold shrink-0">✅ 완료</span>
                              )
                            ) : st === "error" ? (
                              <span className="text-rose-600 font-bold truncate" title={r?.error || r?.message || "오류"}>
                                ❌ 실패
                              </span>
                            ) : st === "uploading" ? (
                              <span className="text-indigo-600 font-bold shrink-0">업로드 중…</span>
                            ) : (
                              <span className="text-slate-400 shrink-0">대기</span>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>

              {/* Editable Drama Scenario & Subtitles Form */}
              <div className="rounded-xl bg-slate-50 border border-slate-200 p-3.5 space-y-3 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <div className="font-bold text-slate-800">시나리오 · 자막 연출 설정</div>
                  <button
                    type="button"
                    onClick={handlePlanDramaShortform}
                    disabled={planningShortform || generatingShortform || !selectedId}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white border border-indigo-200 text-indigo-700 hover:bg-indigo-50 font-semibold disabled:opacity-50"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>{planningShortform ? "기획 중..." : "AI 시나리오·자막 자동 기획"}</span>
                  </button>
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    드라마 제목
                  </label>
                  <input
                    type="text"
                    value={dramaTitle}
                    onChange={(e) => setDramaTitle(e.target.value)}
                    placeholder="예: 새벽 3시, 불 안 켜고도 집안이 영화 같아진 이유"
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    시나리오 / 연출 줄거리 (단순 광고 금지 · 일상 속 자연스러운 등장)
                  </label>
                  <textarea
                    rows={3}
                    value={dramaScenario}
                    onChange={(e) => setDramaScenario(e.target.value)}
                    placeholder="원하는 드라마 상황·인물 행동·상품 등장 장면을 자유롭게 입력하거나 위 [AI 시나리오·자막 자동 기획]을 눌러 자동 작성하세요."
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs leading-relaxed focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                </div>

                <div className="rounded-lg bg-indigo-50/70 border border-indigo-200 px-3 py-2 text-[11px] text-indigo-800">
                  순수 시네마 모드 적용: TTS 대사·화면 자막 오버레이 없이 <b>100% 풀스크린 실사 영상 + 감성 피아노 BGM + 마지막 루아픽 스토어 엔딩 카드</b>만 깔끔하게 연출합니다.
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                      루아픽 스토어 방문/구매 유도 엔딩 문구
                    </label>
                    <input
                      type="text"
                      value={dramaStoreCta}
                      onChange={(e) => setDramaStoreCta(e.target.value)}
                      placeholder="루아픽 스토어에서 지금 확인하기 →"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                      배경음악(BGM) 분위기
                    </label>
                    <select
                      value={dramaBgmMood}
                      onChange={(e) =>
                        setDramaBgmMood(e.target.value as "warm_drama" | "cozy_lofi" | "bright_daily")
                      }
                      className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700"
                    >
                      <option value="warm_drama">따뜻한 K-드라마 피아노</option>
                      <option value="cozy_lofi">아늑한 저녁 감성 로파이</option>
                      <option value="bright_daily">산뜻한 일상 어쿠스틱</option>
                    </select>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={dramaRatio}
                    onChange={(e) => setDramaRatio(e.target.value as "9:16" | "16:9" | "1:1")}
                    className="px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700"
                  >
                    <option value="9:16">9:16 세로 숏폼</option>
                    <option value="16:9">16:9 가로 시네마</option>
                    <option value="1:1">1:1 정사각형</option>
                  </select>
                  <select
                    value={dramaDuration}
                    onChange={(e) => setDramaDuration(Number(e.target.value))}
                    className="px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700"
                  >
                    <option value={18}>18초 풀시네마 (2막 실사+BGM+엔딩)</option>
                    <option value={11}>11초 단편 (1막 실사+BGM+엔딩)</option>
                  </select>
                  <button
                    type="button"
                    onClick={handleGenerateDramaShortform}
                    disabled={generatingShortform || !selectedId || !builderState}
                    className="flex-1 inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 text-white text-xs font-bold hover:from-indigo-700 hover:to-violet-700 disabled:opacity-50 shadow-sm"
                  >
                    <Film className="w-3.5 h-3.5" />
                    <span>
                      {generatingShortform
                        ? "4인 에이전트 실사 제작 중..."
                        : "4인 에이전트 실사 드라마 생성"}
                    </span>
                  </button>
                </div>

                {/* 4-Agent Collaboration & Quality Review Log */}
                {dramaAgentLogs.length > 0 && (
                  <div className="pt-2 border-t border-slate-200 space-y-1.5">
                    <div className="text-[11px] font-bold text-slate-700">
                      4인 AI 제작·검수 에이전트 협업 로그
                    </div>
                    {dramaAgentLogs.map((log, i) => (
                      <div
                        key={i}
                        className="px-2.5 py-1.5 rounded-lg bg-white border border-slate-200 text-[11px] flex items-start justify-between gap-2"
                      >
                        <div>
                          <span className="font-bold text-indigo-700">{log.agent}</span>
                          <div className="text-slate-600 mt-0.5">{log.note}</div>
                        </div>
                        <span className="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 font-bold text-[10px] shrink-0">
                          {log.score ? `${log.score}점` : log.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-3 text-xs pt-1 border-t border-slate-100">
                <div className="p-3 rounded-xl bg-rose-50 border border-rose-200">
                  <div className="font-bold text-rose-800 mb-1">HOOK (0~3초)</div>
                  <p className="text-slate-800">{content.shortform_script.hook_0_3s}</p>
                </div>
                <div className="p-3 rounded-xl bg-blue-50 border border-blue-200">
                  <div className="font-bold text-blue-800 mb-1">BODY (3~12초)</div>
                  <p className="text-slate-800">{content.shortform_script.body_3_12s}</p>
                </div>
                <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200">
                  <div className="font-bold text-emerald-800 mb-1">CTA (12~15초)</div>
                  <p className="text-slate-800">{content.shortform_script.cta_12_15s}</p>
                </div>
                <div className="pt-1">
                  <div className="font-bold text-slate-700 mb-1">장면별 촬영·편집 가이드</div>
                  <ul className="list-disc pl-4 space-y-1 text-slate-600">
                    {content.shortform_script.visual_cues.map((cue, idx) => (
                      <li key={idx}>{cue}</li>
                    ))}
                  </ul>
                </div>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {content.shortform_script.hashtags.map((tag, idx) => (
                    <span
                      key={idx}
                      className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 font-semibold"
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
              <h3 className="font-bold text-sm text-slate-900 mb-3">
                카드뉴스 슬라이드 ({content.card_news.length}장)
              </h3>
              <div className="space-y-2.5">
                {content.card_news.map((slide) => (
                  <div
                    key={slide.slide_no}
                    className="p-3 rounded-xl border border-slate-200 bg-slate-50"
                  >
                    <div className="text-[11px] font-bold text-blue-600">
                      SLIDE 0{slide.slide_no}
                    </div>
                    <div className="font-bold text-xs text-slate-900 mt-0.5">
                      {slide.headline}
                    </div>
                    <p className="text-xs text-slate-600 mt-1">{slide.body}</p>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 p-12 text-center text-slate-500">
          <Sparkles className="w-8 h-8 text-blue-500 mx-auto mb-3" />
          <p className="font-semibold text-slate-800">
            아직 생성된 8섹션 상세페이지가 없습니다.
          </p>
          <p className="text-xs mt-1">
            상단의 [8섹션 AI 자동 구성] 버튼을 눌러 860px 상세페이지와 15초 숏폼 대본을 즉시 생성해 보세요.
          </p>
        </div>
      )}
      {/* In-App Auto-Commerce Video Review Room Modal */}
      {reviewModalOpen && (() => {
        const activeReview =
          reviewItems.find((it) => it.product_id === reviewSelectedId) ||
          reviewItems[0] ||
          null;
        return (
          <div
            className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-xs flex items-center justify-center p-3 sm:p-6"
            onClick={(e) => {
              if (e.target === e.currentTarget) setReviewModalOpen(false);
            }}
          >
            <div className="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-5xl max-h-[90vh] flex flex-col overflow-hidden">
              {/* Modal Header */}
              <div className="flex items-center justify-between gap-3 px-5 py-3.5 border-b border-slate-200 bg-slate-50">
                <div className="flex items-center gap-2">
                  <Film className="w-4 h-4 text-indigo-600" />
                  <span className="font-bold text-sm text-slate-900">
                    루아픽 오토커머스 자체 영상 검수실
                  </span>
                  <span className="px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-700 text-[10px] font-bold">
                    {reviewItems.length}건
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => refreshReviewList(reviewSelectedId)}
                    disabled={loadingReviewList}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-slate-600 text-xs font-semibold hover:bg-slate-100 disabled:opacity-50"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${loadingReviewList ? "animate-spin" : ""}`} />
                    <span>새로고침</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setReviewModalOpen(false)}
                    className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-200 hover:text-slate-900"
                    aria-label="검수실 닫기"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {/* Modal Body */}
              <div className="flex-1 overflow-y-auto grid grid-cols-1 lg:grid-cols-12">
                {/* Left: Video Player & Controls */}
                <div className="lg:col-span-8 p-5 bg-slate-950 text-white flex flex-col justify-between gap-4">
                  {activeReview ? (
                    <>
                      <div className="space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            <div className="text-sm font-bold text-amber-300">
                              🎬 {activeReview.drama_title || activeReview.product_name}
                            </div>
                            <div className="text-[11px] text-slate-400 mt-0.5">
                              {activeReview.product_name}
                              {activeReview.engine ? ` · ${activeReview.engine}` : ""}
                              {activeReview.duration_seconds ? ` · ${activeReview.duration_seconds}초` : ""}
                            </div>
                          </div>
                          <div className="flex items-center gap-1 bg-slate-900 p-1 rounded-lg border border-slate-800 text-[11px]">
                            <button
                              type="button"
                              onClick={() => setReviewMediaTab("mp4")}
                              className={`px-2.5 py-1 rounded-md font-bold ${
                                reviewMediaTab === "mp4"
                                  ? "bg-indigo-600 text-white"
                                  : "text-slate-400 hover:text-white"
                              }`}
                            >
                              완성 MP4
                            </button>
                            <button
                              type="button"
                              onClick={() => setReviewMediaTab("gif")}
                              className={`px-2.5 py-1 rounded-md font-bold ${
                                reviewMediaTab === "gif"
                                  ? "bg-indigo-600 text-white"
                                  : "text-slate-400 hover:text-white"
                              }`}
                            >
                              상단 GIF
                            </button>
                            {activeReview.has_saved_raw_clips && (
                              <button
                                type="button"
                                onClick={() => setReviewMediaTab("raw")}
                                className={`px-2.5 py-1 rounded-md font-bold ${
                                  reviewMediaTab === "raw"
                                    ? "bg-emerald-600 text-white"
                                    : "text-emerald-400 hover:text-white"
                                }`}
                              >
                                보관 원본 ({activeReview.raw_clip_urls?.length || 0})
                              </button>
                            )}
                          </div>
                        </div>

                        {/* Player Stage */}
                        {reviewMediaTab === "mp4" && activeReview.video_url ? (
                          <video
                            key={activeReview.video_url}
                            src={activeReview.video_url}
                            poster={activeReview.first_frame_url || activeReview.cdn_url || activeReview.gif_url || undefined}
                            controls
                            playsInline
                            className="w-full max-h-[52vh] rounded-xl bg-black mx-auto border border-slate-800"
                          />
                        ) : reviewMediaTab === "gif" && (activeReview.cdn_url || activeReview.gif_url) ? (
                          <img
                            src={activeReview.cdn_url || activeReview.gif_url}
                            alt={activeReview.product_name}
                            className="w-full max-h-[52vh] object-contain rounded-xl bg-black mx-auto border border-slate-800"
                          />
                        ) : reviewMediaTab === "raw" && activeReview.raw_clip_urls?.length ? (
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            {activeReview.raw_clip_urls.map((rawUrl, i) => (
                              <div key={rawUrl} className="space-y-1">
                                <div className="text-[11px] font-bold text-emerald-300">
                                  보관된 결제 원본 {i + 1}막 MP4
                                </div>
                                <video
                                  src={rawUrl}
                                  controls
                                  playsInline
                                  className="w-full max-h-72 rounded-lg bg-black border border-slate-800"
                                />
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-10 text-center space-y-2">
                            <Film className="w-8 h-8 text-slate-500 mx-auto" />
                            <div className="text-xs font-bold text-slate-200">
                              {activeReview.status === "GENERATING"
                                ? "백그라운드에서 실사 드라마 영상을 생성 중입니다..."
                                : activeReview.status === "FAILED"
                                  ? "영상 생성 실패 상태입니다."
                                  : "표시할 영상 파일이 아직 없습니다."}
                            </div>
                            {activeReview.failure_reason && (
                              <div className="text-[11px] text-rose-300 max-w-md mx-auto">
                                {activeReview.failure_reason}
                              </div>
                            )}
                          </div>
                        )}

                        {activeReview.scenario_summary && (
                          <div className="rounded-lg bg-slate-900 border border-slate-800 px-3 py-2 text-[11px] text-slate-300 leading-relaxed">
                            <span className="text-amber-300 font-bold mr-1.5">시나리오</span>
                            {activeReview.scenario_summary}
                          </div>
                        )}
                      </div>

                      {/* Modal Action Bar */}
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800">
                        <div className="flex flex-wrap items-center gap-2">
                          {activeReview.video_url && (
                            <a
                              href={activeReview.video_url}
                              download
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-white text-xs font-bold"
                            >
                              <Download className="w-3.5 h-3.5" />
                              <span>MP4 다운로드</span>
                            </a>
                          )}
                          {activeReview.has_saved_raw_clips && (
                            <button
                              type="button"
                              onClick={() => handleRemasterShortform(activeReview.product_id)}
                              disabled={remasteringShortform}
                              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold disabled:opacity-50"
                            >
                              <ShieldCheck className="w-3.5 h-3.5" />
                              <span>{remasteringShortform ? "재합성 중..." : "보관 원본 무료 재합성 ($0)"}</span>
                            </button>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {activeReview.product_id === selectedId && activeReview.video_url && (
                            <button
                              type="button"
                              onClick={() => handleUploadShortformToSns(true)}
                              disabled={snsPublishing || !snsChannels.length}
                              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-500 hover:from-emerald-600 hover:to-teal-600 text-white text-xs font-bold disabled:opacity-50"
                            >
                              <Send className="w-3.5 h-3.5" />
                              <span>
                                {snsPublishing ? "전송 중..." : `선택 ${snsChannels.length}채널 즉시 업로드`}
                              </span>
                            </button>
                          )}
                          {activeReview.product_id !== selectedId && (
                            <button
                              type="button"
                              onClick={() => {
                                setSelectedId(activeReview.product_id);
                                setReviewModalOpen(false);
                              }}
                              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold"
                            >
                              <span>이 상품 스튜디오로 열기</span>
                            </button>
                          )}
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className="py-16 text-center text-slate-400 space-y-2">
                      <Film className="w-10 h-10 mx-auto text-slate-600" />
                      <div className="text-sm font-bold text-slate-200">
                        아직 생성된 숏폼 영상이 없습니다.
                      </div>
                      <div className="text-xs text-slate-400">
                        스튜디오에서 [4인 에이전트 실사 드라마 생성]을 실행하면 이곳 검수실에서 바로 재생·확인하실 수 있습니다.
                      </div>
                    </div>
                  )}
                </div>

                {/* Right: Product Video List & Publish Status */}
                <div className="lg:col-span-4 border-t lg:border-t-0 lg:border-l border-slate-200 bg-slate-50 p-4 space-y-3 overflow-y-auto max-h-[68vh]">
                  <div className="text-xs font-bold text-slate-700">
                    생성·보관된 숏폼 목록 ({reviewItems.length}건)
                  </div>
                  <div className="space-y-2">
                    {reviewItems.map((item) => {
                      const isSel = activeReview?.product_id === item.product_id;
                      return (
                        <button
                          key={item.product_id}
                          type="button"
                          onClick={() => {
                            setReviewSelectedId(item.product_id);
                            setReviewMediaTab(item.video_url ? "mp4" : item.has_saved_raw_clips ? "raw" : "gif");
                          }}
                          className={`w-full text-left p-2.5 rounded-xl border transition-all flex items-start gap-2.5 ${
                            isSel
                              ? "bg-indigo-50 border-indigo-400 ring-1 ring-indigo-300"
                              : "bg-white border-slate-200 hover:border-indigo-300"
                          }`}
                        >
                          <div className="w-12 h-16 rounded-lg bg-slate-900 overflow-hidden shrink-0 flex items-center justify-center">
                            {item.first_frame_url || item.cdn_url || item.gif_url ? (
                              <img
                                src={item.first_frame_url || item.cdn_url || item.gif_url}
                                alt={item.product_name}
                                className="w-full h-full object-cover"
                              />
                            ) : (
                              <Film className="w-4 h-4 text-slate-500" />
                            )}
                          </div>
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="text-xs font-bold text-slate-900 truncate">
                              {item.drama_title || item.product_name}
                            </div>
                            <div className="text-[10px] text-slate-500 truncate">
                              {item.product_name}
                            </div>
                            <div className="flex flex-wrap items-center gap-1">
                              {item.status === "COMPLETED" && item.video_url ? (
                                <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 text-[10px] font-bold">
                                  MP4 완료
                                </span>
                              ) : item.status === "GENERATING" ? (
                                <span className="px-1.5 py-0.5 rounded bg-indigo-100 text-indigo-700 text-[10px] font-bold">
                                  제작 중
                                </span>
                              ) : item.status === "FAILED" ? (
                                <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 text-[10px] font-bold">
                                  실패
                                </span>
                              ) : null}
                              {item.has_saved_raw_clips && (
                                <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 text-[10px] font-bold">
                                  원본 보관
                                </span>
                              )}
                              {item.cdn_url && (
                                <span className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-700 text-[10px] font-bold">
                                  스토어 반영
                                </span>
                              )}
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>

                  {snsJobStatus && (
                    <div className="rounded-xl bg-white border border-indigo-200 p-3 space-y-1.5">
                      <div className="text-[11px] font-bold text-indigo-900">
                        최근 4채널 SNS 발행 상태
                      </div>
                      <div className="text-[11px] text-slate-600">
                        상태: <b>{snsJobStatus.status}</b>
                      </div>
                    </div>
                  )}

                  <div className="pt-2 border-t border-slate-200 flex items-center justify-between text-[11px] text-slate-400">
                    <span>오토커머스 자체 검수실</span>
                    <a
                      href="https://babting22.github.io/work-studio/review.html"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-0.5 text-slate-500 hover:text-indigo-600 hover:underline"
                    >
                      <span>워크스튜디오 열기</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>
                </div>
              </div>
            </div>
          </div>
        );
      })()}
    </div>
  );
}
