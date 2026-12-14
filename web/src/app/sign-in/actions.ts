"use server";

import { requestMagicLink } from "@/lib/api/client";
import { CHECK_EMAIL, describeSignInError, SignInInput, type SignInState } from "@/lib/auth-form";

// Never log the address, and never put it in a returned state: the form already has it.
export async function requestMagicLinkAction(
  _previous: SignInState,
  input: unknown,
): Promise<SignInState> {
  const parsed = SignInInput.safeParse(input);
  if (!parsed.success) {
    return { status: "error", message: parsed.error.issues[0]?.message ?? "", field: true };
  }
  try {
    await requestMagicLink(parsed.data.email);
  } catch (error) {
    return describeSignInError(error);
  }
  // The API's own 202 message is the same for every address; ours adds the 15 minutes.
  return { status: "sent", message: CHECK_EMAIL };
}
