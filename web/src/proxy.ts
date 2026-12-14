import { NextResponse } from "next/server";

// Next 16 renamed middleware.ts to proxy.ts. Only the magic-link landing page goes through
// here: its URL carries a one-time sign-in token, which must not leak to other sites in a
// Referer header (e.g. if the page ever loads a third-party asset or the user clicks out)
// or sit in a shared cache.
export function proxy() {
  const response = NextResponse.next();
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("Cache-Control", "private, no-store");
  return response;
}

export const config = {
  matcher: "/auth/verify",
};
