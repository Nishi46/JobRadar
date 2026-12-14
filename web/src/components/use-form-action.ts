"use client";

import { useState, useTransition } from "react";

import { type ActionState, IDLE } from "@/lib/profile-form";

export type FormAction<I> = (previous: ActionState, input: I) => Promise<ActionState>;

// Runs a Server Action with a typed payload and keeps its result. The forms are controlled
// and submit through this hook rather than <form action>, because React resets a form after
// its action runs, which would wipe what the user typed when the server rejects it.
export function useFormAction<I>(action: FormAction<I>) {
  const [state, setState] = useState<ActionState>(IDLE);
  const [pending, startTransition] = useTransition();

  function run(input: I, onSuccess?: () => void) {
    startTransition(async () => {
      let result: ActionState;
      try {
        result = await action(state, input);
      } catch {
        // The action itself failed to run (network drop, server crash): it never returned.
        result = {
          status: "error",
          message: "We couldn't reach the server. Nothing was saved; please try again.",
          details: [],
        };
      }
      startTransition(() => {
        setState(result);
        if (result.status === "success") onSuccess?.();
      });
    });
  }

  return { state, pending, run };
}
