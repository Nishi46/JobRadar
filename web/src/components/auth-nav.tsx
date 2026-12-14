import Link from "next/link";

import { signOutAction } from "@/app/auth/actions";
import { readSessionToken } from "@/lib/auth/session";

// Signed in = this browser holds a session cookie. The cookie may have been revoked on the
// API side; pages then show the signed-out state, and signing in again replaces it.
export async function AuthNav() {
  const signedIn = (await readSessionToken()) !== undefined;
  if (!signedIn) {
    return (
      <Link
        href="/sign-in"
        className="inline-block rounded-control px-3 py-2 text-sm font-medium text-accent hover:text-accent-strong"
      >
        Sign in
      </Link>
    );
  }
  return (
    <form action={signOutAction}>
      <button
        type="submit"
        className="inline-block min-h-11 rounded-control px-3 py-2 text-sm text-muted hover:text-ink"
      >
        Sign out
      </button>
    </form>
  );
}
