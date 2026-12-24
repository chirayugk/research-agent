import { createHash, randomBytes } from "node:crypto";

import { NextResponse, type NextRequest } from "next/server";

import { BACKEND_URL, OAUTH_COOKIE, internalHeaders } from "@/lib/server/session";
import { publicUrl } from "@/lib/public-url";
import { safeNext } from "@/lib/safe-next";

/**
 * Step 1 of Google sign-in: create `state` (CSRF) and a PKCE verifier, keep them in a
 * short-lived httpOnly cookie, and send the browser to Google's consent screen.
 */
export async function GET(req: NextRequest) {
  const state = randomBytes(24).toString("base64url");
  const verifier = randomBytes(48).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const next = safeNext(req.nextUrl.searchParams.get("next"));

  let url: string;
  try {
    const qs = new URLSearchParams({ state, code_challenge: challenge });
    const r = await fetch(`${BACKEND_URL}/api/auth/google/url?${qs}`, {
      headers: internalHeaders(),
      cache: "no-store",
    });
    if (!r.ok) throw new Error(String(r.status));
    url = ((await r.json()) as { url: string }).url;
  } catch {
    return NextResponse.redirect(publicUrl("/login?error=google_unavailable", req));
  }

  const res = NextResponse.redirect(url);
  res.cookies.set(OAUTH_COOKIE, Buffer.from(JSON.stringify({ state, verifier, next })).toString("base64url"), {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax", // sent on Google's top-level redirect back to us
    path: "/api/auth/google",
    maxAge: 600,
  });
  return res;
}
