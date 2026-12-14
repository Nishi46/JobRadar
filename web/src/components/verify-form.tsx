"use client";

import Link from "next/link";
import { type FormEvent, startTransition, useActionState, useEffect } from "react";

import { type VerifyInput, VERIFY_IDLE, type VerifyState } from "@/lib/auth-form";

import { buttonClass } from "./form-bits";

export type VerifyAction = (previous: VerifyState, input: VerifyInput) => Promise<VerifyState>;

export const VERIFY_PATH = "/auth/verify";

export function VerifyForm({ token, action }: { token: string; action: VerifyAction }) {
  const [state, dispatch, pending] = useActionState(action, VERIFY_IDLE);

  // Take the token out of the address bar and history as soon as the page is live, so it
  // isn't left in history, bookmarks or a screen share. It stays in this component's
  // memory for the button.
  useEffect(() => {
    if (window.location.search !== "") {
      window.history.replaceState(window.history.state, "", VERIFY_PATH);
    }
  }, []);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    startTransition(() => dispatch({ token }));
  }

  if (state.status === "expired") {
    return (
      <div role="alert" className="space-y-2 text-sm">
        <p className="text-danger-ink">{state.message}</p>
        <p>
          <Link href="/sign-in" className="font-medium text-accent underline">
            Get a new sign-in link
          </Link>
        </p>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <button type="submit" disabled={pending} className={buttonClass}>
        {pending ? "Signing in…" : "Sign in"}
      </button>
      {state.status === "error" ? (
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
