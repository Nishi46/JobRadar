"use server";

import { revalidatePath } from "next/cache";

import { updateProfile, uploadResume } from "@/lib/api/client";
import {
  type ActionState,
  describeActionError,
  DigestInput,
  FactsInput,
  FiltersInput,
  invalidInput,
  ResumeInput,
} from "@/lib/profile-form";

// The input is `unknown` on purpose: a Server Action is a public POST endpoint, so the
// typed form payload is re-validated here before anything reaches the API.

function refreshPages() {
  // The profile page shows the new values; the feed may now filter differently.
  revalidatePath("/profile");
  revalidatePath("/");
}

export async function uploadResumeAction(
  _previous: ActionState,
  input: unknown,
): Promise<ActionState> {
  const parsed = ResumeInput.safeParse(input);
  if (!parsed.success) return invalidInput(parsed.error);
  try {
    await uploadResume(parsed.data.resumeText);
  } catch (error) {
    return describeActionError(error, "resume");
  }
  refreshPages();
  return {
    status: "success",
    message: "Done. We read your resume; review the skills and experience below.",
  };
}

export async function saveFactsAction(
  _previous: ActionState,
  input: unknown,
): Promise<ActionState> {
  const parsed = FactsInput.safeParse(input);
  if (!parsed.success) return invalidInput(parsed.error);
  try {
    await updateProfile({ facts: parsed.data });
  } catch (error) {
    return describeActionError(error, "profile");
  }
  refreshPages();
  return { status: "success", message: "Skills and experience saved." };
}

export async function saveFiltersAction(
  _previous: ActionState,
  input: unknown,
): Promise<ActionState> {
  const parsed = FiltersInput.safeParse(input);
  if (!parsed.success) return invalidInput(parsed.error);
  try {
    await updateProfile({ filters: parsed.data });
  } catch (error) {
    return describeActionError(error, "profile");
  }
  refreshPages();
  return { status: "success", message: "Filters saved." };
}

export async function saveDigestAction(
  _previous: ActionState,
  input: unknown,
): Promise<ActionState> {
  const parsed = DigestInput.safeParse(input);
  if (!parsed.success) return invalidInput(parsed.error);
  try {
    await updateProfile({ digestEnabled: parsed.data.enabled });
  } catch (error) {
    return describeActionError(error, "profile");
  }
  revalidatePath("/profile"); // the feed doesn't depend on this setting
  return {
    status: "success",
    message: parsed.data.enabled
      ? "Email on: we'll send you new matches."
      : "Email off: we won't send you matches.",
  };
}
