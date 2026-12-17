"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3,
  Bot,
  FileSpreadsheet,
  PackageSearch,
  ShieldCheck,
  Zap,
} from "lucide-react";

const NAV_ITEMS = [
  { href: "/", label: "정산·순이익 대시보드", icon: BarChart3 },
  { href: "/products", label: "소싱·프라이싱·승인", icon: PackageSearch },
  { href: "/content", label: "상세페이지·숏폼 스튜디오", icon: FileSpreadsheet },
  { href: "/cs-orders", label: "발주 워커·AI CS 관제", icon: Bot },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      {/* Sidebar */}
      <aside className="w-64 shrink-0 bg-slate-950 text-slate-100 flex flex-col border-r border-slate-800">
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

        <div className="p-4 m-3 rounded-xl bg-slate-900 border border-slate-800 text-xs text-slate-300">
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
      </aside>

      {/* Main Content */}
      <main className="flex-1 min-w-0 overflow-y-auto">
        <div className="max-w-7xl mx-auto px-6 py-8">{children}</div>
      </main>
    </div>
  );
}
