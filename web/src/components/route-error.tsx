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
    <section role="alert" className="rounded border border-red-300 bg-red-50 p-6">
      <h2 className="font-medium text-red-900">{title}</h2>
      <p className="mt-2 text-sm text-red-800">
        {error.digest ? `Error reference: ${error.digest}` : error.message}
      </p>
      <button type="button" onClick={reset} className="mt-4 rounded border px-3 py-1 text-sm">
        Try again
      </button>
    </section>
  );
}
