import { NextResponse, type NextRequest } from "next/server";

import {
  BACKEND_URL,
  forwardHeaders,
  isSameOrigin,
  setSessionCookies,
  type TokenPair,
} from "@/lib/server/session";

export async function POST(req: NextRequest) {
  if (!isSameOrigin(req)) {
    return NextResponse.json({ detail: "Cross-origin request rejected" }, { status: 403 });
  }
  const body = await req.text();
  let upstream: Response;
  try {
    upstream = await fetch(`${BACKEND_URL}/api/auth/login`, {
      method: "POST",
      headers: { "content-type": "application/json", ...forwardHeaders(req) },
      body,
      cache: "no-store",
    });
  } catch {
    return NextResponse.json({ detail: "The research service is unavailable." }, { status: 502 });
  }
  const data = await upstream.json().catch(() => ({}));
  if (!upstream.ok) {
    const res = NextResponse.json(data, { status: upstream.status });
    const retry = upstream.headers.get("retry-after");
    if (retry) res.headers.set("retry-after", retry);
    return res;
  }
  const tokens = data as TokenPair;
  const res = NextResponse.json({ user: tokens.user });
  setSessionCookies(res, tokens);
  return res;
}
