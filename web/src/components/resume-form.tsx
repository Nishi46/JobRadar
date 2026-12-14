"use client";

import { type FormEvent, useId, useState } from "react";

import { characterCount, RESUME_MAX_CHARS, type ResumeInput } from "@/lib/profile-form";

import { buttonClass, FormStatus, inputClass } from "./form-bits";
import { Notice } from "./states";
import { type FormAction, useFormAction } from "./use-form-action";

export function ResumeForm({
  hasResume,
  action,
}: {
  hasResume: boolean;
  action: FormAction<ResumeInput>;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const { state, pending, run } = useFormAction(action);

  const count = characterCount(text);
  const over = count - RESUME_MAX_CHARS;
  const blank = text.trim() === "";
  const needsConfirmation = hasResume && !confirmed;
  const disabled = pending || blank || over > 0 || needsConfirmation;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled) return;
    run({ resumeText: text }, () => {
      // The text is stored server-side now; don't keep personal data sitting in the page.
      setText("");
      setConfirmed(false);
    });
  }

  return (
    <form onSubmit={submit} className="space-y-3" aria-busy={pending}>
      <label htmlFor={`${id}-text`} className="block text-sm font-medium">
        {hasResume ? "Paste a new resume" : "Paste your resume"}
      </label>
      <p id={`${id}-help`} className="text-xs text-muted">
        Plain text is fine. We read it once to pick out your skills, tracks and experience, and
        never show it back to you or anyone else.
      </p>
      <textarea
        id={`${id}-text`}
        value={text}
        onChange={(event) => setText(event.target.value)}
        rows={12}
        spellCheck={false}
        aria-describedby={`${id}-help ${id}-count`}
        aria-invalid={over > 0}
        readOnly={pending}
        className={`${inputClass} font-mono text-xs leading-relaxed`}
        placeholder="Jane Doe — Software Engineer…"
      />
      <p
        id={`${id}-count`}
        className={`text-xs tabular-nums ${over > 0 ? "font-medium text-danger-ink" : "text-muted"}`}
      >
        {count.toLocaleString("en-US")} / {RESUME_MAX_CHARS.toLocaleString("en-US")} characters
        {over > 0 ? ` (${over.toLocaleString("en-US")} over the limit)` : null}
      </p>

      {hasResume ? (
        <Notice>
          <p>
            Reading a new resume <strong>replaces your skills, tracks, seniority and years</strong>,
            including any edits you made below. Your filters stay as they are.
          </p>
          <label className="mt-2 flex min-h-11 items-center gap-2">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
              className="accent-accent"
            />
            Replace my current skills and experience
          </label>
        </Notice>
      ) : null}

      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" disabled={disabled} className={buttonClass}>
          {pending ? "Reading your resume…" : "Read my resume"}
        </button>
        {pending ? (
          <span role="status" className="text-xs text-muted">
            This can take up to a minute.
          </span>
        ) : null}
      </div>
      <FormStatus state={state} />
    </form>
  );
}
