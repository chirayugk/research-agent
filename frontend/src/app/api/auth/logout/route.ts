import { NextResponse, type NextRequest } from "next/server";

import {
  BACKEND_URL,
  REFRESH_COOKIE,
  clearSessionCookies,
  internalHeaders,
  isSameOrigin,
} from "@/lib/server/session";

export async function POST(req: NextRequest) {
  if (!isSameOrigin(req)) {
    return NextResponse.json({ detail: "Cross-origin request rejected" }, { status: 403 });
  }
  const refresh = req.cookies.get(REFRESH_COOKIE)?.value;
  if (refresh) {
    // Revoke server-side so the refresh token is dead even if it was copied.
    await fetch(`${BACKEND_URL}/api/auth/logout`, {
      method: "POST",
      headers: { "content-type": "application/json", ...internalHeaders() },
      body: JSON.stringify({ refresh_token: refresh }),
      cache: "no-store",
    }).catch(() => undefined);
  }
  const res = new NextResponse(null, { status: 204 });
  clearSessionCookies(res);
  return res;
}
