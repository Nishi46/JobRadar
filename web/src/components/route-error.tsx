"use client";

// Rendered by each route's error.tsx (error boundaries must be client components).
// In production Next.js replaces server error messages with a digest, so nothing from the
// API response reaches the browser.

export function RouteError({
  title,
  error,
  reset,
}: {
  title: string;
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <section
      role="alert"
      className="rounded-card border border-danger-ink/30 bg-danger-soft px-5 py-6 text-danger-ink"
    >
      <h1 className="font-display text-lg">{title}</h1>
      <p className="mt-2 text-sm">The server may be down or busy. Trying again usually works.</p>
      <p className="mt-1 font-mono text-xs opacity-80">
        {error.digest ? `Reference: ${error.digest}` : error.message}
      </p>
      <button
        type="button"
        onClick={reset}
        className="mt-4 rounded-control border border-danger-ink/40 bg-surface px-3 py-2 text-sm font-medium"
      >
        Try again
      </button>
    </section>
  );
}
