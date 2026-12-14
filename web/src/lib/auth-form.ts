// Shared by the sign-in Server Actions (server) and their forms (browser): what each action
// accepts, what it returns, and how an API failure is worded. Server Actions are public
// endpoints, so the actions re-validate with these schemas (D-057).
//
// Nothing here echoes or logs the email address: the states carry wording only.

import { z } from "zod";

import { ApiError } from "./api/errors";

export const SignInInput = z.object({
  email: z.email("Enter an email address like name@example.com.").max(320),
});

// The API caps tokens too; this only stops obviously wrong input before a network call.
export const VerifyInput = z.object({ token: z.string().trim().min(1).max(512) });

export type SignInInput = z.infer<typeof SignInInput>;
export type VerifyInput = z.infer<typeof VerifyInput>;

export type SignInState =
  | { status: "idle" }
  | { status: "sent"; message: string }
  // field: the message belongs to the email input (aria-describedby), not the whole form.
  | { status: "error"; message: string; field: boolean };

export const SIGN_IN_IDLE: SignInState = { status: "idle" };

// Shown for every accepted request, whether or not the address has an account (D-055).
export const CHECK_EMAIL =
  "Check your email. If the address can receive mail, a sign-in link is on its way. It works once and expires in 15 minutes.";

export function describeSignInError(error: unknown): SignInState {
  const status = error instanceof ApiError ? error.status : undefined;
  switch (status) {
    case 422:
      return {
        status: "error",
        message: "That doesn't look like an email address. Check it and try again.",
        field: true,
      };
    case 429:
      return {
        status: "error",
        message: "Too many sign-in links for this address. Try again in 15 minutes.",
        field: false,
      };
    case 503:
      return {
        status: "error",
        message: "We couldn't send the email just now. Please try again in a minute.",
        field: false,
      };
    case 404:
      return {
        status: "error",
        message: "Email sign-in isn't turned on for this server.",
        field: false,
      };
    case null:
      return {
        status: "error",
        message: "We couldn't reach the server. Please try again.",
        field: false,
      };
    default:
      return {
        status: "error",
        message: "Something went wrong on our side. Please try again.",
        field: false,
      };
  }
}

// Success never returns: the action redirects. "expired" swaps the button for a link back
// to /sign-in, because pressing it again can't work.
export type VerifyState =
  | { status: "idle" }
  | { status: "expired"; message: string }
  | { status: "error"; message: string };

export const VERIFY_IDLE: VerifyState = { status: "idle" };

export const LINK_EXPIRED = "This sign-in link expired or was already used.";

export function describeVerifyError(error: unknown): VerifyState {
  const status = error instanceof ApiError ? error.status : undefined;
  switch (status) {
    case 401:
    case 422:
      return { status: "expired", message: LINK_EXPIRED };
    case 404:
      return { status: "error", message: "Email sign-in isn't turned on for this server." };
    case null:
      return {
        status: "error",
        message: "We couldn't reach the server. Please try again.",
      };
    default:
      return {
        status: "error",
        message: "Something went wrong on our side. Please try again.",
      };
  }
}
