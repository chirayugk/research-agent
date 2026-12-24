"use client";

/** Browser-side API client. All calls go through the same-origin BFF at /api/backend. */

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

type FastApiDetail = string | { msg: string; loc?: (string | number)[] }[] | undefined;

export function describeError(detail: FastApiDetail, fallback = "Something went wrong"): string {
  if (!detail) return fallback;
  if (typeof detail === "string") return detail;
  return detail
    .map((d) => {
      const field = d.loc?.filter((x) => x !== "body").join(".");
      const msg = d.msg.replace(/^Value error, /, "");
      return field ? `${field}: ${msg}` : msg;
    })
    .join("; ");
}

export function redirectToLogin(): void {
  const next = window.location.pathname + window.location.search;
  // Deliberate full reload: drops all client-side cached data from the expired session.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.href = `/login?next=${encodeURIComponent(next)}`;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api/backend${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init.headers ?? {}) },
  });
  if (res.status === 401) {
    redirectToLogin();
    throw new ApiError(401, "Your session has expired.");
  }
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: FastApiDetail };
    throw new ApiError(res.status, describeError(data.detail, `Request failed (${res.status})`));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const fetcher = <T,>(path: string) => api<T>(path);

export async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = (await res.json().catch(() => ({}))) as { detail?: FastApiDetail } & T;
  if (!res.ok) {
    let msg = describeError(data.detail, `Request failed (${res.status})`);
    if (res.status === 429) {
      const wait = Number(res.headers.get("retry-after"));
      if (wait) msg += ` (about ${Math.ceil(wait / 60)} min)`;
    }
    throw new ApiError(res.status, msg);
  }
  return data;
}
