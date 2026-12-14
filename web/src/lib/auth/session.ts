import "server-only";

import { cookies, headers } from "next/headers";

// The session token from POST /auth/verify (D-055) lives only in this cookie: httpOnly,
// so page scripts can't read it, and SameSite=Lax, so it isn't sent on cross-site POSTs
// (Server Actions are POSTs). The browser drops it at the API's expires_at; the API
// doesn't extend sessions, so neither does the cookie.
export const SESSION_COOKIE = "jr_session";

export async function readSessionToken(): Promise<string | undefined> {
  const value = (await cookies()).get(SESSION_COOKIE)?.value;
  return value === undefined || value === "" ? undefined : value;
}

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

// Secure everywhere except plain-http localhost, where a Secure cookie isn't stored by
// every browser (Safari) and `next dev` / `next start` serve http.
export function isPlainLocalhost(host: string | null, forwardedProto: string | null): boolean {
  if (host === null) return false;
  const hostname = host.startsWith("[")
    ? host.slice(0, host.indexOf("]") + 1)
    : (host.split(":")[0] ?? "");
  const proto = forwardedProto?.split(",")[0]?.trim().toLowerCase() ?? "http";
  return LOCAL_HOSTS.has(hostname.toLowerCase()) && proto === "http";
}

export async function setSessionCookie(token: string, expiresAt: string): Promise<void> {
  const requestHeaders = await headers();
  const secure = !isPlainLocalhost(
    requestHeaders.get("host"),
    requestHeaders.get("x-forwarded-proto"),
  );
  (await cookies()).set(SESSION_COOKIE, token, {
    httpOnly: true,
    secure,
    sameSite: "lax",
    path: "/",
    expires: new Date(expiresAt),
  });
}

export async function clearSessionCookie(): Promise<void> {
  (await cookies()).delete(SESSION_COOKIE);
}
