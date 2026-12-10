import type { ReactNode } from "react";

// Plain, shared page states so every route shows the same loading / empty / error shapes.
// No design system yet: just enough structure to see what each route does.

export function LoadingState({ label }: { label: string }) {
  return (
    <p role="status" aria-live="polite" className="py-8 text-sm text-gray-500">
      {label}
    </p>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <section className="rounded border border-dashed border-gray-300 p-6">
      <h2 className="font-medium">{title}</h2>
      {children ? <div className="mt-2 text-sm text-gray-600">{children}</div> : null}
    </section>
  );
}
