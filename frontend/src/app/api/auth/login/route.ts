import { NextRequest, NextResponse } from "next/server";
import { SESSION_COOKIE_NAME, signSessionToken } from "@/lib/auth";

export async function POST(request: NextRequest) {
  const expectedPassword = (process.env.DASHBOARD_PASSWORD || "").trim();
  if (!expectedPassword) {
    return NextResponse.json({ ok: true, mode: "OPEN_LOCAL" });
  }

  let body: { password?: string } = {};
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "잘못된 요청 형식입니다." }, { status: 400 });
  }

  const supplied = String(body.password || "").trim();
  if (!supplied || supplied !== expectedPassword) {
    return NextResponse.json(
      { detail: "비밀번호가 올바르지 않습니다." },
      { status: 401 }
    );
  }

  const token = await signSessionToken(expectedPassword);
  const res = NextResponse.json({ ok: true });
  const isHttps =
    request.headers.get("x-forwarded-proto") === "https" ||
    request.nextUrl.protocol === "https:";

  res.cookies.set({
    name: SESSION_COOKIE_NAME,
    value: token,
    httpOnly: true,
    sameSite: "lax",
    secure: isHttps,
    path: "/",
    maxAge: 60 * 60 * 24 * 30, // 30 days
  });
  return res;
}
