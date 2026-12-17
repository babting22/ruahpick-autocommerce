import type { Metadata } from "next";
import "./globals.css";
import AppShell from "@/components/AppShell";

export const metadata: Metadata = {
  title: "Auto-Commerce Studio | 위탁판매 무인 자동화 대시보드",
  description:
    "소싱, 프라이싱, 상세페이지·숏폼 생성, 자동 발주, 정산 대시보드, AI CS 통합 자동화 시스템",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ko">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
