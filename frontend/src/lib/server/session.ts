import "server-only";

import type { NextRequest, NextResponse } from "next/server";

/**
 * Session handling for the Backend-for-Frontend (BFF).
 *
 * The browser never sees a token. FastAPI issues an access JWT + a rotating refresh token;
 * we keep both in httpOnly cookies and attach the access token as a Bearer header when
 * proxying. JavaScript in the page cannot read them (XSS can't exfiltrate a session).
 */

export const ACCESS_COOKIE = "ra_at";
export const REFRESH_COOKIE = "ra_rt";
export const OAUTH_COOKIE = "ra_oauth"; // Google sign-in state + PKCE verifier (10 min)
export const BACKEND_URL = (process.env.BACKEND_URL ?? "http://localhost:8000").replace(/\/$/, "");
const REFRESH_DAYS = Number(process.env.REFRESH_TOKEN_DAYS ?? 7);
const SECURE = process.env.NODE_ENV === "production";

export type SessionUser = {
  id: string;
  email: string;
  name: string | null;
  role: "user" | "admin";
};

export type TokenPair = {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  user: SessionUser;
};

export function setSessionCookies(res: NextResponse, t: TokenPair): void {
  const base = { httpOnly: true, secure: SECURE, sameSite: "lax" as const, path: "/" };
  // Expire the access cookie a minute early so we refresh before the JWT itself expires.
  res.cookies.set(ACCESS_COOKIE, t.access_token, { ...base, maxAge: Math.max(t.expires_in - 60, 30) });
  res.cookies.set(REFRESH_COOKIE, t.refresh_token, { ...base, maxAge: REFRESH_DAYS * 86400 });
}

export function clearSessionCookies(res: NextResponse): void {
  res.cookies.set(ACCESS_COOKIE, "", { path: "/", maxAge: 0 });
  res.cookies.set(REFRESH_COOKIE, "", { path: "/", maxAge: 0 });
}

/** Proves to the API that a call comes from this web app (see INTERNAL_API_KEY). */
export function internalHeaders(): Record<string, string> {
  const key = process.env.INTERNAL_API_KEY;
  return key ? { "x-internal-key": key } : {};
}

/** Headers to forward so the API can rate-limit and audit by the real client. */
export function forwardHeaders(req: NextRequest): Record<string, string> {
  const h: Record<string, string> = internalHeaders();
  const xff = req.headers.get("x-forwarded-for");
  if (xff) h["x-forwarded-for"] = xff;
  const ua = req.headers.get("user-agent");
  if (ua) h["user-agent"] = ua;
  return h;
}

/**
 * CSRF defence in depth (cookies are already SameSite=Lax): state-changing requests
 * must come from our own origin.
 */
export function isSameOrigin(req: NextRequest): boolean {
  const origin = req.headers.get("origin");
  if (origin) {
    try {
      return new URL(origin).host === req.headers.get("host");
    } catch {
      return false;
    }
  }
  const site = req.headers.get("sec-fetch-site");
  return site === null || site === "same-origin" || site === "none";
}

// Several requests can need a refresh at the same moment; share one backend call.
const inflight = new Map<string, Promise<TokenPair | null>>();

export function refreshTokens(refreshToken: string, req: NextRequest): Promise<TokenPair | null> {
  const existing = inflight.get(refreshToken);
  if (existing) return existing;
  const p = (async () => {
    try {
      const r = await fetch(`${BACKEND_URL}/api/auth/refresh`, {
        method: "POST",
        headers: { "content-type": "application/json", ...forwardHeaders(req) },
        body: JSON.stringify({ refresh_token: refreshToken }),
        cache: "no-store",
      });
      return r.ok ? ((await r.json()) as TokenPair) : null;
    } catch {
      return null;
    }
  })();
  inflight.set(refreshToken, p);
  // Keep the result briefly so near-simultaneous requests reuse it.
  void p.finally(() => setTimeout(() => inflight.delete(refreshToken), 10_000));
  return p;
}
