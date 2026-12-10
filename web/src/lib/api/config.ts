import "server-only";

import { z } from "zod";

// Server-only on purpose (D-041): no NEXT_PUBLIC_ prefix, so the URL (and the auth token
// that joins it with sign-in) is never inlined into the browser bundle. Read lazily, at
// request time, so `next build` works without a backend or an .env.local.
const ApiEnv = z.object({ JOBRADAR_API_URL: z.url() });

export function apiBaseUrl(): string {
  const parsed = ApiEnv.safeParse(process.env);
  if (!parsed.success) {
    throw new Error(
      "JOBRADAR_API_URL is missing or not a URL. Copy web/.env.example to web/.env.local.",
    );
  }
  return parsed.data.JOBRADAR_API_URL;
}
