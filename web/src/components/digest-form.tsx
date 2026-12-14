"use client";

import { type FormEvent, useState } from "react";

import type { DigestInput } from "@/lib/profile-form";

import { buttonClass, FormStatus } from "./form-bits";
import { type FormAction, useFormAction } from "./use-form-action";

// Saved on an explicit button press, like the other sections, so a stray click doesn't
// silently unsubscribe anyone.
export function DigestForm({
  enabled,
  action,
}: {
  enabled: boolean;
  action: FormAction<DigestInput>;
}) {
  const [checked, setChecked] = useState(enabled);
  const [saved, setSaved] = useState(enabled);
  const { state, pending, run } = useFormAction(action);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = checked;
    run({ enabled: next }, () => setSaved(next));
  }

  return (
    <form onSubmit={submit} className="space-y-4" aria-busy={pending}>
      <label className="flex min-h-11 items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          checked={checked}
          onChange={(event) => setChecked(event.target.checked)}
          className="accent-accent"
        />
        Email me new matches
      </label>
      <button type="submit" disabled={pending || checked === saved} className={buttonClass}>
        {pending ? "Saving…" : "Save email setting"}
      </button>
      <FormStatus state={state} />
    </form>
  );
}
