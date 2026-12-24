import { NextResponse, type NextRequest } from "next/server";

import {
  BACKEND_URL,
  OAUTH_COOKIE,
  forwardHeaders,
  setSessionCookies,
  type TokenPair,
} from "@/lib/server/session";
import { publicUrl } from "@/lib/public-url";
import { safeNext } from "@/lib/safe-next";

type Pending = { state: string; verifier: string; next: string };

/** Step 2: Google redirects here with ?code&state. Check state, let the API verify, sign in. */
export async function GET(req: NextRequest) {
  const params = req.nextUrl.searchParams;
  const fail = (message: string) => {
    const url = publicUrl("/login", req);
    url.searchParams.set("error", message);
    const res = NextResponse.redirect(url);
    res.cookies.set(OAUTH_COOKIE, "", { path: "/api/auth/google", maxAge: 0 });
    return res;
  };

  let pending: Pending | null = null;
  try {
    const raw = req.cookies.get(OAUTH_COOKIE)?.value;
    pending = raw ? (JSON.parse(Buffer.from(raw, "base64url").toString()) as Pending) : null;
  } catch {
    pending = null;
  }

  if (params.get("error")) return fail("Google sign-in was cancelled.");
  const code = params.get("code");
  if (!pending || !code || params.get("state") !== pending.state) {
    return fail("Your sign-in session expired. Please try again.");
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${BACKEND_URL}/api/auth/google`, {
      method: "POST",
      headers: { "content-type": "application/json", ...forwardHeaders(req) },
      body: JSON.stringify({ code, code_verifier: pending.verifier }),
      cache: "no-store",
    });
  } catch {
    return fail("The research service is unavailable.");
  }
  const data = (await upstream.json().catch(() => ({}))) as Partial<TokenPair> & { detail?: unknown };
  if (!upstream.ok) {
    return fail(typeof data.detail === "string" ? data.detail : "Google sign-in failed.");
  }

  const res = NextResponse.redirect(publicUrl(safeNext(pending.next), req));
  res.cookies.set(OAUTH_COOKIE, "", { path: "/api/auth/google", maxAge: 0 });
  setSessionCookies(res, data as TokenPair);
  return res;
}
