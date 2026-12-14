"use client";

import Link from "next/link";
import { useState } from "react";

import type { MyFeedback } from "@/lib/api/schemas";
import {
  type FeedbackAction,
  type FeedbackInput,
  type FeedbackResult,
  type RelevanceKind,
  runFeedback,
} from "@/lib/feedback-form";

import { WrongFieldForm } from "./wrong-field-form";

const RELEVANCE: ReadonlyArray<{ kind: RelevanceKind; label: string }> = [
  { kind: "good_match", label: "Good match" },
  { kind: "not_relevant", label: "Not relevant" },
  { kind: "applied", label: "Applied" },
];

const LABEL = Object.fromEntries(RELEVANCE.map(({ kind, label }) => [kind, label])) as Record<
  RelevanceKind,
  string
>;

type Failure = Extract<FeedbackResult, { status: "error" }> & { input: FeedbackInput };

// The user's relevance verdict on one card. Feedback is an append-only log on the server
// (D-037), so "changing your mind" is another click that adds a row, and pressing the
// current verdict again sends nothing. The pressed state flips at once and rolls back if
// the server says no.
export function FeedbackButtons({
  postingId,
  matchRunId,
  title,
  initial,
  hasFields,
  action,
}: {
  postingId: number;
  matchRunId: number;
  title: string;
  initial: MyFeedback | null;
  hasFields: boolean;
  action: FeedbackAction;
}) {
  const [saved, setSaved] = useState<MyFeedback | null>(initial);
  const [shown, setShown] = useState<MyFeedback | null>(initial);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [announcement, setAnnouncement] = useState("");

  async function send(input: Extract<FeedbackInput, { kind: RelevanceKind }>) {
    setShown(input.kind);
    setFailure(null);
    setPending(true);
    const result = await runFeedback(action, input);
    setPending(false);
    if (result.status === "saved") {
      setSaved(input.kind);
      setAnnouncement(`Saved: ${LABEL[input.kind]}.`);
      return;
    }
    setShown(saved);
    setFailure({ ...result, input });
    setAnnouncement("");
  }

  function choose(kind: RelevanceKind) {
    if (pending || (kind === saved && failure === null)) return;
    // One id per click; a retry below reuses it, so the server sees a replay, not a new row.
    void send({ clientEventId: crypto.randomUUID(), postingId, matchRunId, kind });
  }

  function retry() {
    if (failure !== null && failure.input.kind !== "wrong_field") {
      void send(failure.input);
    }
  }

  return (
    <div className="space-y-2">
      <div
        role="group"
        aria-label={`Your feedback on ${title}`}
        className="flex flex-wrap items-center gap-2"
      >
        {RELEVANCE.map(({ kind, label }) => {
          const pressed = shown === kind;
          return (
            <button
              key={kind}
              type="button"
              aria-pressed={pressed}
              aria-disabled={pending || undefined}
              onClick={() => choose(kind)}
              className={`inline-flex min-h-11 items-center rounded-control border px-3 text-sm ${
                pressed
                  ? "border-accent bg-accent-soft font-medium text-accent-strong"
                  : "border-line text-ink hover:border-line-strong"
              } ${pending ? "cursor-wait" : ""}`}
            >
              {label}
            </button>
          );
        })}
      </div>
      <p role="status" className="sr-only">
        {announcement}
      </p>
      {failure !== null ? (
        <div role="alert" className="text-sm text-danger-ink">
          {failure.message}{" "}
          {failure.signedOut ? (
            <Link href="/sign-in" className="font-medium underline">
              Sign in again
            </Link>
          ) : null}
          {failure.retryable ? (
            <button type="button" onClick={retry} className="font-medium underline">
              Try again
            </button>
          ) : null}
        </div>
      ) : null}
      {hasFields ? (
        <WrongFieldForm postingId={postingId} matchRunId={matchRunId} action={action} />
      ) : null}
    </div>
  );
}
