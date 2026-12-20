"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BarChart3,
  Bot,
  Cloud,
  FileSpreadsheet,
  Link2,
  LogOut,
  PackageSearch,
  ShieldCheck,
  X,
  Zap,
} from "lucide-react";
import {
  detectLiveConnectionMode,
  getLiveApiBase,
  getStaticSnapshot,
  IS_STATIC_MODE,
  setLiveApiBase,
  STATIC_AUTH_HASH,
  STATIC_AUTH_STORAGE_KEY,
} from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "정산·순이익 대시보드", short: "대시보드", icon: BarChart3 },
  { href: "/products", label: "소싱·프라이싱·승인", short: "소싱", icon: PackageSearch },
  { href: "/content", label: "상세페이지·숏폼 스튜디오", short: "상세페이지", icon: FileSpreadsheet },
  { href: "/cs-orders", label: "발주 워커·AI CS 관제", short: "발주·CS", icon: Bot },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const isLoginRoute = pathname === "/login" || pathname === "/login/";

  const [authReady, setAuthReady] = useState(!IS_STATIC_MODE || isLoginRoute);
  const [liveApiUrl, setLiveApiUrl] = useState("");
  const [connMode, setConnMode] = useState<"CUSTOM_LIVE" | "LOCAL_PC_LIVE" | "SNAPSHOT">("SNAPSHOT");
  const [snapshotTime, setSnapshotTime] = useState<string | null>(null);
  const [showServerModal, setShowServerModal] = useState(false);
  const [serverDraft, setServerDraft] = useState("");

  useEffect(() => {
    if (!IS_STATIC_MODE) return;
    setLiveApiUrl(getLiveApiBase());
    setServerDraft(getLiveApiBase());
    detectLiveConnectionMode().then(setConnMode).catch(() => {});
    getStaticSnapshot()
      .then((s) => setSnapshotTime(s.exported_at_kst || null))
      .catch(() => {});

    if (isLoginRoute) {
      setAuthReady(true);
      return;
    }
    const stored = window.localStorage.getItem(STATIC_AUTH_STORAGE_KEY);
    if (stored !== STATIC_AUTH_HASH) {
      router.replace("/login");
    } else {
      setAuthReady(true);
    }
  }, [isLoginRoute, router]);

  if (isLoginRoute) {
    return <>{children}</>;
  }

  if (!authReady) {
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center text-slate-400 text-sm">
        보안 인증 확인 중...
      </div>
    );
  }

  const handleLogout = async () => {
    if (IS_STATIC_MODE) {
      window.localStorage.removeItem(STATIC_AUTH_STORAGE_KEY);
      router.replace("/login");
      return;
    }
    await fetch("/api/auth/logout", { method: "POST" });
    router.replace("/login");
    router.refresh();
  };

  const handleSaveServerUrl = () => {
    setLiveApiBase(serverDraft);
    setLiveApiUrl(getLiveApiBase());
    setShowServerModal(false);
    window.location.reload();
  };

  const isNavActive = (href: string) => {
    const normPath = pathname.replace(/\/$/, "") || "/";
    const normHref = href.replace(/\/$/, "") || "/";
    return normPath === normHref;
  };

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-slate-50 text-slate-900">
      {/* Mobile Top Bar */}
      <header className="lg:hidden bg-slate-950 text-white px-4 py-3 border-b border-slate-800 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <div className="w-7 h-7 rounded-lg bg-blue-600 flex items-center justify-center shrink-0">
              <Zap className="w-4 h-4 text-white" />
            </div>
            <div className="min-w-0">
              <div className="font-bold text-sm truncate">Auto-Commerce</div>
              {IS_STATIC_MODE && (
                <div className="text-[10px] text-sky-300 truncate">
                  {connMode === "CUSTOM_LIVE"
                    ? "라이브 서버 연결됨"
                    : connMode === "LOCAL_PC_LIVE"
                    ? "PC 라이브 백엔드 자동 연결"
                    : snapshotTime
                    ? `스냅샷 조회 · ${snapshotTime}`
                    : "GitHub Pages 조회 모드"}
                </div>
              )}
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {IS_STATIC_MODE && (
              <button
                onClick={() => setShowServerModal(true)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-sky-300 text-xs font-medium hover:text-white"
              >
                <Link2 className="w-3.5 h-3.5" />
                <span>서버</span>
              </button>
            )}
            <button
              onClick={handleLogout}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-xs font-medium hover:text-white"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span>잠금</span>
            </button>
          </div>
        </div>
        <nav className="grid grid-cols-4 gap-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = isNavActive(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`flex flex-col items-center justify-center gap-1 py-2 rounded-xl text-[11px] font-semibold transition-colors ${
                  active
                    ? "bg-blue-600 text-white"
                    : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{item.short}</span>
              </Link>
            );
          })}
        </nav>
      </header>

      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex w-64 shrink-0 bg-slate-950 text-slate-100 flex-col border-r border-slate-800">
        <div className="px-6 py-6 border-b border-slate-800">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-blue-600 flex items-center justify-center shadow-lg shadow-blue-600/30">
              <Zap className="w-5 h-5 text-white" />
            </div>
            <div>
              <div className="font-bold text-sm tracking-tight text-white">
                Auto-Commerce
              </div>
              <div className="text-[11px] text-slate-400">
                위탁판매 E2E 무인 스튜디오
              </div>
            </div>
          </div>
        </div>

        <nav className="flex-1 px-3 py-5 space-y-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = isNavActive(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-colors ${
                  active
                    ? "bg-blue-600 text-white shadow-sm"
                    : "text-slate-300 hover:bg-slate-800/80 hover:text-white"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="p-4 m-3 rounded-xl bg-slate-900 border border-slate-800 text-xs text-slate-300 space-y-3">
          {IS_STATIC_MODE && (
            <div className="pb-2.5 border-b border-slate-800 space-y-1.5">
              <div
                className={`flex items-center gap-1.5 font-semibold ${
                  connMode === "SNAPSHOT" ? "text-sky-400" : "text-emerald-400"
                }`}
              >
                <Cloud className="w-3.5 h-3.5" />
                <span>
                  {connMode === "CUSTOM_LIVE"
                    ? "라이브 API 연결됨"
                    : connMode === "LOCAL_PC_LIVE"
                    ? "PC 라이브 서버 자동 연결"
                    : "GitHub Pages 조회 모드"}
                </span>
              </div>
              {snapshotTime && connMode === "SNAPSHOT" && (
                <div className="text-[11px] text-slate-400">
                  최신 동기화: {snapshotTime}
                </div>
              )}
              <button
                onClick={() => setShowServerModal(true)}
                className="w-full inline-flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-sky-300 text-[11px] font-semibold transition-colors"
              >
                <Link2 className="w-3.5 h-3.5" />
                <span>라이브 서버 연결 설정</span>
              </button>
            </div>
          )}

          <div>
            <div className="flex items-center gap-2 font-semibold text-emerald-400 mb-1.5">
              <ShieldCheck className="w-4 h-4" />
              <span>Fail-Safe 안전장치 가동중</span>
            </div>
            <ul className="space-y-1 text-[11px] text-slate-400">
              <li>• 재고 5개 미만 자동 품절 락</li>
              <li>• 순마진 5% 미만 역마진 락</li>
              <li>• 시중가 대비 바가지 원가 차단</li>
            </ul>
          </div>
          <button
            onClick={handleLogout}
            className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white text-xs font-semibold transition-colors"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span>외부 접속 로그아웃</span>
          </button>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 min-w-0 overflow-y-auto">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6 sm:py-8">
          {children}
        </div>
      </main>

      {/* Optional Live Backend Server Modal (GitHub Pages mode) */}
      {showServerModal && (
        <div className="fixed inset-0 z-50 bg-slate-950/70 flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-white rounded-2xl border border-slate-200 shadow-2xl p-6 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-slate-900">
                라이브 백엔드 서버 연결 (선택)
              </h2>
              <button
                onClick={() => setShowServerModal(false)}
                className="p-1 rounded-lg text-slate-400 hover:text-slate-700"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-slate-600 leading-relaxed">
              기본 상태에서는 PC가 꺼져 있어도 GitHub Pages에 동기화된 최신
              스냅샷 데이터를 오류 없이 조회할 수 있습니다. Render 등 상시
              백엔드 URL을 입력하면 모바일에서도 실시간 소싱·스마트스토어 등록이
              가능합니다.
            </p>
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1.5">
                백엔드 API URL (비워두면 스냅샷 모드)
              </label>
              <input
                type="url"
                value={serverDraft}
                onChange={(e) => setServerDraft(e.target.value)}
                placeholder="https://your-backend.onrender.com"
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-300 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>
            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                onClick={() => {
                  setServerDraft("");
                  setLiveApiBase("");
                  setLiveApiUrl("");
                  setShowServerModal(false);
                  window.location.reload();
                }}
                className="px-3.5 py-2 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold"
              >
                스냅샷 모드로 전환
              </button>
              <button
                onClick={handleSaveServerUrl}
                className="px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold"
              >
                저장 및 새로고침
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
