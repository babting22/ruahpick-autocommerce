"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BarChart3,
  Bot,
  FileSpreadsheet,
  LogOut,
  PackageSearch,
  ShieldCheck,
  Zap,
} from "lucide-react";

const NAV_ITEMS = [
  { href: "/", label: "정산·순이익 대시보드", short: "대시보드", icon: BarChart3 },
  { href: "/products", label: "소싱·프라이싱·승인", short: "소싱", icon: PackageSearch },
  { href: "/content", label: "상세페이지·숏폼 스튜디오", short: "상세페이지", icon: FileSpreadsheet },
  { href: "/cs-orders", label: "발주 워커·AI CS 관제", short: "발주·CS", icon: Bot },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();

  if (pathname === "/login") {
    return <>{children}</>;
  }

  const handleLogout = async () => {
    await fetch("/api/auth/logout", { method: "POST" });
    router.replace("/login");
    router.refresh();
  };

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-slate-50 text-slate-900">
      {/* Mobile Top Bar */}
      <header className="lg:hidden bg-slate-950 text-white px-4 py-3 border-b border-slate-800 space-y-2.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-blue-600 flex items-center justify-center">
              <Zap className="w-4 h-4 text-white" />
            </div>
            <span className="font-bold text-sm">Auto-Commerce</span>
          </div>
          <button
            onClick={handleLogout}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-xs font-medium hover:text-white"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span>잠금</span>
          </button>
        </div>
        <nav className="grid grid-cols-4 gap-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = pathname === item.href;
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
            const active = pathname === item.href;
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
          <div>
            <div className="flex items-center gap-2 font-semibold text-emerald-400 mb-1.5">
              <ShieldCheck className="w-4 h-4" />
              <span>Fail-Safe 안전장치 가동중</span>
            </div>
            <ul className="space-y-1 text-[11px] text-slate-400">
              <li>• 재고 5개 미만 자동 품절 락</li>
              <li>• 순마진 18% 미만 역마진 락</li>
              <li>• 상표권·KC인증 자동 필터링</li>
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
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6 sm:py-8">{children}</div>
      </main>
    </div>
  );
}
