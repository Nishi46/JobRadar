import type { Metadata } from "next";
import Link from "next/link";

import { VerifyForm } from "@/components/verify-form";
import { EmptyState } from "@/components/states";

import { verifyAction } from "../actions";

// The header (src/proxy.ts) is what counts; the meta tag covers a page served without it.
export const metadata: Metadata = {
  title: "Finish signing in",
  referrer: "no-referrer",
  robots: { index: false, follow: false },
};

// Rendering this page must never use the token: mail scanners and link previews GET it.
// The token only goes to the API when the user presses the button (verifyAction).
export default async function VerifyPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { token } = await searchParams;
  if (typeof token !== "string" || token.trim() === "") {
    return (
      <EmptyState title="This sign-in link is incomplete" headingLevel={1}>
        <p>
          Open the link from your email again, or{" "}
          <Link href="/sign-in" className="text-accent underline">
            ask for a new one
          </Link>
          .
        </p>
      </EmptyState>
    );
  }
  return (
    <div className="mx-auto max-w-md space-y-4">
      <header>
        <h1 className="font-display text-2xl sm:text-3xl">Finish signing in</h1>
        <p className="mt-1 text-sm text-muted">
          Press the button to sign in on this device. The link works once.
        </p>
      </header>
      <section className="rounded-card border border-line bg-surface p-4 sm:p-6">
        <VerifyForm token={token} action={verifyAction} />
      </section>
    </div>
  );
}
