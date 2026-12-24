import type { NextRequest } from "next/server";

/**
 * The site's public origin, for redirects. Behind a host's proxy (Render, Docker) the
 * request URL carries the server's bind address (e.g. http://0.0.0.0:10000), not the
 * address the browser used. APP_URL wins if set; Render sets RENDER_EXTERNAL_URL itself.
 */
export function publicOrigin(req: NextRequest): string {
  const configured = process.env.APP_URL || process.env.RENDER_EXTERNAL_URL;
  if (configured) return configured.replace(/\/$/, "");
  return req.nextUrl.origin; // local dev: the request URL is already right
}

/** Absolute URL on this site for `path` (which may include a query string). */
export function publicUrl(path: string, req: NextRequest): URL {
  return new URL(path, publicOrigin(req));
}
