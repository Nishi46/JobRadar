import Link from "next/link";
import type { ReactNode } from "react";

// Shared page states so every route shows the same loading / empty / notice shapes.

export function LoadingState({ label }: { label: string }) {
  return (
    <div role="status" aria-live="polite" className="space-y-3 py-6">
      <span className="sr-only">{label}</span>
      <p aria-hidden="true" className="text-sm text-muted">
        {label}
      </p>
      {[0, 1, 2].map((row) => (
        <div
          key={row}
          aria-hidden="true"
          className="h-20 animate-pulse rounded-card border border-line bg-surface motion-reduce:animate-none"
        />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  headingLevel = 2,
}: {
  title: string;
  children?: ReactNode;
  headingLevel?: 1 | 2;
}) {
  const Heading = headingLevel === 1 ? "h1" : "h2";
  return (
    <section className="rounded-card border border-dashed border-line-strong bg-surface px-5 py-8">
      <Heading className="font-display text-lg">{title}</Heading>
      {children ? <div className="mt-2 max-w-prose text-sm text-muted">{children}</div> : null}
    </section>
  );
}

export function Notice({
  tone = "warn",
  children,
}: {
  tone?: "warn" | "info";
  children: ReactNode;
}) {
  const style =
    tone === "warn"
      ? "border-warn-ink/30 bg-warn-soft text-warn-ink"
      : "border-accent/30 bg-accent-soft text-accent-strong";
  return <div className={`rounded-control border px-3 py-2 text-sm ${style}`}>{children}</div>;
}

// The 401 state: no session cookie, or one the API no longer accepts (expired or revoked),
// so the way out is always a fresh sign-in.
export function SignedOutState() {
  return (
    <EmptyState title="You're signed out" headingLevel={1}>
      <p>
        <Link href="/sign-in" className="font-medium text-accent underline">
          Sign in
        </Link>{" "}
        to see your matches. If you were signed in before, your session has probably expired.
      </p>
      {process.env.NODE_ENV === "development" ? (
        <p className="mt-2">
          Local development without email: set <code>JOBRADAR_DEV_PROFILE</code> in{" "}
          <code>web/.env.local</code> to a profile made with <code>make profile</code>, and run the
          API with <code>make api</code>.
        </p>
      ) : null}
    </EmptyState>
  );
}
