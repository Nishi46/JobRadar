import type { ReactNode } from "react";

import type { ActionState } from "@/lib/profile-form";

export const inputClass =
  "w-full rounded-control border border-line-strong bg-surface px-3 py-2 text-sm text-ink placeholder:text-muted/70 focus:border-accent";

export const buttonClass =
  "inline-flex min-h-11 items-center justify-center rounded-control bg-accent px-4 text-sm font-medium text-white hover:bg-accent-strong disabled:cursor-not-allowed disabled:opacity-50";

// Success is a polite status; errors interrupt (role="alert") so they're announced as
// soon as the server answers.
export function FormStatus({ state }: { state: ActionState }) {
  if (state.status === "idle") return null;
  if (state.status === "success") {
    return (
      <p role="status" className="text-sm text-accent-strong">
        {state.message}
      </p>
    );
  }
  return (
    <div
      role="alert"
      className="rounded-control border border-danger-ink/30 bg-danger-soft px-3 py-2 text-sm text-danger-ink"
    >
      <p>{state.message}</p>
      {state.details.length > 0 ? (
        <ul className="mt-1 list-disc pl-5">
          {state.details.map((detail, index) => (
            <li key={index}>{detail}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function CheckboxGroup<V extends string>({
  legend,
  hint,
  options,
  labels,
  selected,
  onChange,
}: {
  legend: string;
  hint?: ReactNode;
  options: readonly V[];
  labels: Record<V, string>;
  selected: readonly V[];
  onChange: (next: V[]) => void;
}) {
  function toggle(value: V, checked: boolean) {
    // Keep the canonical option order, so saving doesn't reorder the stored list.
    onChange(options.filter((o) => (o === value ? checked : selected.includes(o))));
  }
  return (
    <fieldset>
      <legend className="text-sm font-medium">{legend}</legend>
      {hint ? <p className="text-xs text-muted">{hint}</p> : null}
      <div className="mt-2 flex flex-wrap gap-2">
        {options.map((value) => (
          <label
            key={value}
            className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-control border border-line px-3 text-sm has-[:checked]:border-accent has-[:checked]:bg-accent-soft"
          >
            <input
              type="checkbox"
              checked={selected.includes(value)}
              onChange={(event) => toggle(value, event.target.checked)}
              className="accent-accent"
            />
            {labels[value]}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

// "" means "not set" (null); anything else must be a whole, non-negative number.
export function parseOptionalInt(text: string): number | null | "invalid" {
  const trimmed = text.trim();
  if (trimmed === "") return null;
  if (!/^\d+$/.test(trimmed)) return "invalid";
  return Number(trimmed);
}
