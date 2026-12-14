import "server-only";

import { z } from "zod";

// Server-only on purpose (D-040): no NEXT_PUBLIC_ prefix, so the URL and the identity sent
// with each call never reach the browser bundle. Read lazily, at request time, so
// `next build` works without a backend or an .env.local.
const ApiEnv = z.object({
  JOBRADAR_API_URL: z.url(),
  // Dev auth stub (D-039): the profile name sent as X-Dev-Profile. Unset = signed out.
  JOBRADAR_DEV_PROFILE: z.preprocess(
    (value) => (typeof value === "string" && value.trim() === "" ? undefined : value),
    z.string().trim().optional(),
  ),
});

function apiEnv(): z.infer<typeof ApiEnv> {
  const parsed = ApiEnv.safeParse(process.env);
  if (!parsed.success) {
    throw new Error(
      `Web config is invalid (${parsed.error.issues.map((i) => i.path.join(".")).join(", ")}). ` +
        "Copy web/.env.example to web/.env.local.",
    );
  }
  return parsed.data;
}

export function apiBaseUrl(): string {
  return apiEnv().JOBRADAR_API_URL;
}

export function devProfileName(): string | undefined {
  return apiEnv().JOBRADAR_DEV_PROFILE;
}
