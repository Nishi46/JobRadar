import { authHeaders } from "@/lib/api/client";
import { apiBaseUrl } from "@/lib/api/config";

// POST /api/learn/{postingId}: proxies the API's streamed "what would I need to learn"
// note (POST /me/postings/{id}/learn) to the browser, unchanged.
//
// Why a route handler (D-040): the browser can't call FastAPI directly, because the API
// URL and the caller's identity (authHeaders) are server-only. Server components can't
// stream a body into a client hook, and Server Actions return values, not byte streams.
//
// Contract with the client (LearnPanel, useCompletion's "text" protocol):
// - 200: text/plain chunks as the model writes them; `x-learn-cache: hit|miss`.
// - Any error before the stream: JSON { detail } with the API's status (401, 404, 409,
//   502, 503), or 502 when the API is unreachable.
// - An error after text was sent: the API cuts the body off; the upstream read fails,
//   the stream we return errors with it, and the browser's reader rejects.
//
// The note is personal data: nothing here logs the body.

const UPSTREAM_TIMEOUT_MS = 60_000;
const TEXT = "text/plain; charset=utf-8";

function json(status: number, detail: string): Response {
  return Response.json({ detail }, { status, headers: { "cache-control": "private, no-store" } });
}

function positiveInt(value: string): number | undefined {
  if (!/^\d+$/.test(value)) return undefined;
  const n = Number(value);
  return Number.isSafeInteger(n) && n > 0 ? n : undefined;
}

async function upstreamDetail(response: Response): Promise<string> {
  const body: unknown = await response.json().catch(() => null);
  if (typeof body === "object" && body !== null && "detail" in body) {
    const { detail } = body as { detail: unknown };
    if (typeof detail === "string") return detail;
  }
  return `API returned ${response.status}`;
}

// Same-origin means the Origin's host is the host the browser addressed: the
// X-Forwarded-Host a deploy proxy sets, else Host. Not `request.url`, which is the
// server's own view (`next start` calls itself localhost while the browser is on
// 127.0.0.1; behind a proxy it is an internal address). The scheme is ignored because
// a proxy terminates TLS. Only the first X-Forwarded-Host counts (the client-facing one).
function sameHost(origin: string, request: Request): boolean {
  let originHost: string;
  try {
    originHost = new URL(origin).host;
  } catch {
    return false;
  }
  const forwarded = request.headers.get("x-forwarded-host")?.split(",")[0]?.trim();
  const addressed = forwarded || request.headers.get("host") || new URL(request.url).host;
  return originHost.toLowerCase() === addressed.toLowerCase();
}

export async function POST(
  request: Request,
  { params }: { params: Promise<{ postingId: string }> },
): Promise<Response> {
  // A cookie-authenticated POST that spends money: refuse cross-site callers. (Server
  // Actions get this check from Next; route handlers don't.) Browsers always send
  // Origin on a cross-origin POST, so a missing header is a same-origin or non-browser
  // caller.
  const origin = request.headers.get("origin");
  if (origin !== null && !sameHost(origin, request)) {
    return json(403, "cross-site request refused");
  }

  const postingId = positiveInt((await params).postingId);
  if (postingId === undefined) return json(404, "posting not found");

  let upstream: Response;
  try {
    upstream = await fetch(new URL(`/me/postings/${postingId}/learn`, apiBaseUrl()), {
      method: "POST",
      headers: { accept: TEXT, ...(await authHeaders()) },
      cache: "no-store",
      // The browser leaving aborts the upstream request too, so the API stops the model.
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)]),
    });
  } catch {
    return json(502, "API unreachable");
  }

  if (!upstream.ok || upstream.body === null) {
    return json(upstream.ok ? 502 : upstream.status, await upstreamDetail(upstream));
  }
  return new Response(upstream.body, {
    status: 200,
    headers: {
      "content-type": TEXT,
      "cache-control": "private, no-store",
      "x-learn-cache": upstream.headers.get("x-learn-cache") === "hit" ? "hit" : "miss",
    },
  });
}
