// Shared by the feedback Server Action (server) and the card buttons (browser): the payload
// a card sends, the result it gets back, and how a failure is worded (docs/API.md
// "POST /feedback", D-037). The action re-validates with FeedbackInput because Server
// Actions are public endpoints.

import { z } from "zod";

import { ApiError } from "./api/errors";
import { RemotePolicy, Seniority, Track } from "./api/schemas";

// The fields a feed card shows, so the only ones a user can call wrong from a card.
export const CARD_FIELDS = ["track", "seniority", "remote_policy", "locations", "salary"] as const;
export type CardField = (typeof CARD_FIELDS)[number];

export const CARD_FIELD_LABEL: Record<CardField, string> = {
  track: "Track",
  seniority: "Seniority",
  remote_policy: "Remote policy",
  locations: "Locations",
  salary: "Pay",
};

// Strict, like the API (extra keys are 422): a stray `field` or `source` is a bug, not noise.
const Base = z.strictObject({
  // Made once per click and reused on retries, so a retry is a replay, not a second row.
  clientEventId: z.uuid(),
  postingId: z.number().int().nonnegative(),
  matchRunId: z.number().int().nonnegative(),
});

const Relevance = Base.extend({ kind: z.enum(["good_match", "not_relevant", "applied"]) });

// `correctedValue` absent = "wrong, I don't know the right value". When present it must have
// the field's value shape (docs/API.md); salary corrections aren't offered from a card.
const WrongField = z.discriminatedUnion("field", [
  Base.extend({
    kind: z.literal("wrong_field"),
    field: z.literal("track"),
    correctedValue: z.array(Track).min(1).optional(),
  }),
  Base.extend({
    kind: z.literal("wrong_field"),
    field: z.literal("seniority"),
    correctedValue: Seniority.optional(),
  }),
  Base.extend({
    kind: z.literal("wrong_field"),
    field: z.literal("remote_policy"),
    correctedValue: RemotePolicy.optional(),
  }),
  Base.extend({
    kind: z.literal("wrong_field"),
    field: z.literal("locations"),
    correctedValue: z.array(z.string().trim().min(1).max(200)).max(50).optional(),
  }),
  Base.extend({ kind: z.literal("wrong_field"), field: z.literal("salary") }),
]);

export const FeedbackInput = z.union([Relevance, WrongField]);
export type FeedbackInput = z.infer<typeof FeedbackInput>;
export type RelevanceKind = z.infer<typeof Relevance>["kind"];

export type FeedbackResult =
  | { status: "saved" }
  // signedOut: the message gets a link to /sign-in. retryable: a retry with the same
  // client_event_id may succeed (network, 5xx); validation and 404s won't.
  | { status: "error"; message: string; retryable: boolean; signedOut: boolean };

export function describeFeedbackError(error: unknown): FeedbackResult {
  const status = error instanceof ApiError ? error.status : undefined;
  const fail = (message: string, retryable = false, signedOut = false): FeedbackResult => ({
    status: "error",
    message,
    retryable,
    signedOut,
  });
  switch (status) {
    case 401:
      return fail("You're signed out, so this wasn't saved.", false, true);
    case 404:
      return fail("This match is no longer in your feed, so this wasn't saved.");
    case 409:
      // Same event id, different body: shouldn't happen from one click.
      return fail("This click was already recorded differently. Reload the page and try again.");
    case 422:
      return fail("The server didn't accept this feedback.");
    case null:
      return fail("We couldn't reach the server. Not saved.", true);
    default:
      return fail("Something went wrong on our side. Not saved.", true);
  }
}

export type FeedbackAction = (input: FeedbackInput) => Promise<FeedbackResult>;

// Runs the Server Action from a component; a thrown error (network drop, server crash)
// becomes a retryable failure instead of an unhandled rejection.
export async function runFeedback(
  action: FeedbackAction,
  input: FeedbackInput,
): Promise<FeedbackResult> {
  try {
    return await action(input);
  } catch {
    return {
      status: "error",
      message: "We couldn't reach the server. Not saved.",
      retryable: true,
      signedOut: false,
    };
  }
}
