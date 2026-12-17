import { NextRequest, NextResponse } from "next/server";
import {
  isLocalHostHeader,
  SESSION_COOKIE_NAME,
  verifySessionToken,
} from "@/lib/auth";

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  // Allow static assets and authentication routes
  if (
    pathname.startsWith("/_next") ||
    pathname.startsWith("/products/") ||
    pathname.startsWith("/generated/") ||
    pathname === "/favicon.ico" ||
    pathname === "/login" ||
    pathname.startsWith("/api/auth/")
  ) {
    return NextResponse.next();
  }

  const password = (process.env.DASHBOARD_PASSWORD || "").trim();
  if (!password) {
    return NextResponse.next();
  }

  // Allow friction-free local desk access unless FORCE_LOCAL_AUTH=true
  const forceLocal = process.env.FORCE_LOCAL_AUTH === "true";
  const isLocal = isLocalHostHeader(request.headers.get("host"));
  if (isLocal && !forceLocal) {
    return NextResponse.next();
  }

  const token = request.cookies.get(SESSION_COOKIE_NAME)?.value;
  const valid = await verifySessionToken(token, password);
  if (valid) {
    return NextResponse.next();
  }

  if (pathname.startsWith("/api/")) {
    return NextResponse.json(
      { detail: "외부 접속 인증이 필요합니다. 먼저 로그인해 주세요." },
      { status: 401 }
    );
  }

  const loginUrl = request.nextUrl.clone();
  loginUrl.pathname = "/login";
  loginUrl.searchParams.set("next", pathname);
  return NextResponse.redirect(loginUrl);
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
