"use server";

import { postFeedback } from "@/lib/api/client";
import { describeFeedbackError, FeedbackInput, type FeedbackResult } from "@/lib/feedback-form";

// Card feedback (D-037). The server copies provenance onto the row, so the client sends
// only what the user did; the payload is re-validated because this is a public endpoint.
// No revalidatePath: the buttons already show the new state, and every page that shows
// my_feedback renders per request.
export async function submitFeedbackAction(input: unknown): Promise<FeedbackResult> {
  const parsed = FeedbackInput.safeParse(input);
  if (!parsed.success) {
    return {
      status: "error",
      message: "This feedback wasn't valid.",
      retryable: false,
      signedOut: false,
    };
  }
  try {
    await postFeedback({ ...parsed.data, source: "card" });
  } catch (error) {
    return describeFeedbackError(error);
  }
  return { status: "saved" };
}
