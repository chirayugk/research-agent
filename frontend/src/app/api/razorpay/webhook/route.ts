import { NextResponse, type NextRequest } from "next/server";

import { BACKEND_URL, internalHeaders } from "@/lib/server/session";

/**
 * Razorpay -> FastAPI relay. The API isn't publicly reachable, so Razorpay calls this URL.
 * The raw body and signature header are passed through untouched; the API verifies them.
 */
export async function POST(req: NextRequest) {
  const body = await req.arrayBuffer();
  try {
    const upstream = await fetch(`${BACKEND_URL}/api/billing/webhook`, {
      method: "POST",
      headers: {
        ...internalHeaders(),
        "content-type": req.headers.get("content-type") ?? "application/json",
        "x-razorpay-signature": req.headers.get("x-razorpay-signature") ?? "",
      },
      body,
      cache: "no-store",
    });
    return new NextResponse(upstream.body, {
      status: upstream.status,
      headers: { "content-type": "application/json" },
    });
  } catch {
    // Non-2xx makes Razorpay retry later.
    return NextResponse.json({ detail: "unavailable" }, { status: 502 });
  }
}
