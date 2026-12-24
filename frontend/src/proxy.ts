import { NextResponse, type NextRequest } from "next/server";

import { publicUrl } from "@/lib/public-url";

/**
 * Optimistic route gating only: redirect based on the presence of a session cookie.
 * Real authentication and authorization happen in the FastAPI backend on every call.
 */

const PROTECTED = ["/dashboard", "/briefs", "/admin"];
const AUTH_PAGES = ["/login", "/register"];

export function proxy(req: NextRequest) {
  const { pathname, search } = req.nextUrl;
  const hasSession = Boolean(req.cookies.get("ra_rt")?.value);

  if (!hasSession && PROTECTED.some((p) => pathname === p || pathname.startsWith(`${p}/`))) {
    return NextResponse.redirect(
      publicUrl(`/login?next=${encodeURIComponent(pathname + search)}`, req),
    );
  }
  if (hasSession && AUTH_PAGES.includes(pathname)) {
    return NextResponse.redirect(publicUrl("/dashboard", req));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/dashboard/:path*", "/briefs/:path*", "/admin/:path*", "/login", "/register"],
};
