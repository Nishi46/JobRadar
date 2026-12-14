"use client";

import { type FormEvent, startTransition, useActionState, useState } from "react";

import { SIGN_IN_IDLE, type SignInInput, type SignInState } from "@/lib/auth-form";

import { buttonClass, inputClass } from "./form-bits";

export type SignInAction = (previous: SignInState, input: SignInInput) => Promise<SignInState>;

// Controlled and dispatched with a typed payload (D-057), so a 429 or 503 doesn't wipe
// the address the user typed.
export function SignInForm({ action }: { action: SignInAction }) {
  const [email, setEmail] = useState("");
  const [state, dispatch, pending] = useActionState(action, SIGN_IN_IDLE);
  const fieldError = state.status === "error" && state.field ? state.message : null;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    startTransition(() => dispatch({ email: email.trim() }));
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-3">
      <div>
        <label htmlFor="sign-in-email" className="block text-sm font-medium">
          Email address
        </label>
        <input
          id="sign-in-email"
          type="email"
          name="email"
          autoComplete="email"
          inputMode="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          aria-invalid={fieldError ? true : undefined}
          aria-describedby={fieldError ? "sign-in-email-error" : undefined}
          className={`mt-1 ${inputClass}`}
        />
        {fieldError ? (
          <p id="sign-in-email-error" role="alert" className="mt-1 text-sm text-danger-ink">
            {fieldError}
          </p>
        ) : null}
      </div>
      <button type="submit" disabled={pending || email.trim() === ""} className={buttonClass}>
        {pending ? "Sending…" : "Email me a sign-in link"}
      </button>
      {state.status === "sent" ? (
        <p role="status" className="text-sm text-accent-strong">
          {state.message}
        </p>
      ) : null}
      {state.status === "error" && !state.field ? (
        <p
          role="alert"
          className="rounded-control border border-danger-ink/30 bg-danger-soft px-3 py-2 text-sm text-danger-ink"
        >
          {state.message}
        </p>
      ) : null}
    </form>
  );
}
