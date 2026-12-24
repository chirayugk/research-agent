import { NextResponse, type NextRequest } from "next/server";

import {
  ACCESS_COOKIE,
  BACKEND_URL,
  REFRESH_COOKIE,
  clearSessionCookies,
  forwardHeaders,
  isSameOrigin,
  refreshTokens,
  setSessionCookies,
  type TokenPair,
} from "@/lib/server/session";

/**
 * Authenticated proxy: /api/backend/<path> -> FastAPI /api/<path> with the Bearer token
 * from the httpOnly cookie. Transparently refreshes an expired access token once.
 * Streams responses through untouched (used for Server-Sent Events).
 *
 * Only an allowlist of API paths is reachable: in particular the auth token endpoints
 * are NOT, so tokens can never be returned to browser JavaScript.
 */

const ALLOWED = [/^runs(\/[\w-]+(\/events)?)?$/, /^admin\/(users|runs|stats)(\/[\w-]+)?$/, /^auth\/me(\/usage)?$/, /^billing\/(checkout|confirm)$/];

async function handler(req: NextRequest, ctx: RouteContext<"/api/backend/[...path]">) {
  const { path } = await ctx.params;
  const sub = path.join("/");
  if (!ALLOWED.some((re) => re.test(sub))) {
    return NextResponse.json({ detail: "Not found" }, { status: 404 });
  }
  if (req.method !== "GET" && req.method !== "HEAD" && !isSameOrigin(req)) {
    return NextResponse.json({ detail: "Cross-origin request rejected" }, { status: 403 });
  }

  let access = req.cookies.get(ACCESS_COOKIE)?.value;
  const refresh = req.cookies.get(REFRESH_COOKIE)?.value;
  let renewed: TokenPair | null = null;

  if (!access && refresh) {
    renewed = await refreshTokens(refresh, req);
    access = renewed?.access_token;
  }
  if (!access) return unauthorized();

  const body = req.method === "GET" || req.method === "HEAD" ? undefined : await req.text();
  const url = `${BACKEND_URL}/api/${sub}${req.nextUrl.search}`;

  const call = (token: string) =>
    fetch(url, {
      method: req.method,
      headers: {
        authorization: `Bearer ${token}`,
        accept: req.headers.get("accept") ?? "application/json",
        ...(body !== undefined ? { "content-type": "application/json" } : {}),
        ...forwardHeaders(req),
      },
      body,
      cache: "no-store",
      signal: req.signal, // client disconnects (e.g. closing the SSE tab) abort upstream
    });

  let upstream: Response;
  try {
    upstream = await call(access);
    if (upstream.status === 401 && refresh && !renewed) {
      renewed = await refreshTokens(refresh, req);
      if (!renewed) return unauthorized();
      upstream = await call(renewed.access_token);
    }
  } catch {
    if (req.signal.aborted) return new NextResponse(null, { status: 499 });
    return NextResponse.json({ detail: "The research service is unavailable." }, { status: 502 });
  }

  const headers = new Headers();
  for (const h of ["content-type", "retry-after"]) {
    const v = upstream.headers.get(h);
    if (v) headers.set(h, v);
  }
  if (headers.get("content-type")?.startsWith("text/event-stream")) {
    headers.set("cache-control", "no-cache, no-transform");
    headers.set("x-accel-buffering", "no");
  } else {
    headers.set("cache-control", "no-store");
  }
  const res = new NextResponse(upstream.body, { status: upstream.status, headers });
  if (renewed) setSessionCookies(res, renewed);
  if (upstream.status === 401) clearSessionCookies(res);
  return res;
}

function unauthorized() {
  const res = NextResponse.json({ detail: "Not authenticated" }, { status: 401 });
  clearSessionCookies(res);
  return res;
}

export { handler as DELETE, handler as GET, handler as PATCH, handler as POST };
