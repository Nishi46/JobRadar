import type { Metadata } from "next";

import { SignInForm } from "@/components/sign-in-form";

import { requestMagicLinkAction } from "./actions";

export const metadata: Metadata = { title: "Sign in" };

export default function SignInPage() {
  return (
    <div className="mx-auto max-w-md space-y-4">
      <header>
        <h1 className="font-display text-2xl sm:text-3xl">Sign in</h1>
        <p className="mt-1 text-sm text-muted">
          We&apos;ll email you a link. No password: the link signs you in, and the first one creates
          your account.
        </p>
      </header>
      <section className="rounded-card border border-line bg-surface p-4 sm:p-6">
        <SignInForm action={requestMagicLinkAction} />
      </section>
    </div>
  );
}
