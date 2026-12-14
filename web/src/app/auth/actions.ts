"use server";

import { redirect, unstable_rethrow } from "next/navigation";

import { ApiError, getProfile, signOut, verifyMagicLink } from "@/lib/api/client";
import { describeVerifyError, VerifyInput, type VerifyState } from "@/lib/auth-form";
import { clearSessionCookie, readSessionToken, setSessionCookie } from "@/lib/auth/session";

// Runs only on the user's click (a POST), never while rendering /auth/verify: mail scanners
// GET links, and a GET that used the token up would sign nobody in (docs/API.md).
export async function verifyAction(_previous: VerifyState, input: unknown): Promise<VerifyState> {
  const parsed = VerifyInput.safeParse(input);
  if (!parsed.success) return describeVerifyError(null);
  let destination: string;
  try {
    const session = await verifyMagicLink(parsed.data.token);
    await setSessionCookie(session.sessionToken, session.expiresAt);
    destination = await landingFor(session.sessionToken);
  } catch (error) {
    return describeVerifyError(error);
  }
  // Outside the try: redirect() works by throwing.
  redirect(destination);
}

// New accounts (no resume yet) start on the profile page; everyone else on the feed.
async function landingFor(sessionToken: string): Promise<string> {
  try {
    const profile = await getProfile(sessionToken);
    return profile.hasResume ? "/" : "/profile";
  } catch (error) {
    unstable_rethrow(error);
    // The sign-in itself worked; the feed page shows its own error or empty state.
    const status = error instanceof ApiError ? (error.status ?? "unreachable") : "unknown";
    console.warn(`sign-in: profile lookup failed (${status}); landing on the feed`);
    return "/";
  }
}

export async function signOutAction(): Promise<void> {
  const token = await readSessionToken();
  if (token !== undefined) {
    try {
      await signOut(token);
    } catch (error) {
      unstable_rethrow(error);
      // Still sign out locally: the cookie is what makes this browser signed in. A session
      // the API didn't revoke still expires on its own (30 days, D-055).
      console.warn("sign-out: the API call failed; cleared the cookie anyway");
    }
  }
  await clearSessionCookie();
  redirect("/sign-in");
}
