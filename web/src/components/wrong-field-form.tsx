"use client";

import Link from "next/link";
import { type FormEvent, useId, useState } from "react";

import type { RemotePolicy, Seniority, Track } from "@/lib/api/schemas";
import {
  CARD_FIELD_LABEL,
  CARD_FIELDS,
  type CardField,
  type FeedbackAction,
  type FeedbackInput,
  type FeedbackResult,
  runFeedback,
} from "@/lib/feedback-form";
import { REMOTE_LABEL, SENIORITY_LABEL, TRACK_LABEL } from "@/lib/format";

import { CheckboxGroup, inputClass } from "./form-bits";

const TRACKS = Object.keys(TRACK_LABEL) as Track[];
const SENIORITIES = Object.keys(SENIORITY_LABEL) as Seniority[];
const REMOTE_POLICIES = Object.keys(REMOTE_LABEL) as RemotePolicy[];

export type WrongFieldDraft = {
  field: CardField;
  tracks: Track[];
  seniority: Seniority | "";
  remotePolicy: RemotePolicy | "";
  locations: string;
};

export const EMPTY_DRAFT: WrongFieldDraft = {
  field: "track",
  tracks: [],
  seniority: "",
  remotePolicy: "",
  locations: "",
};

// The documented body for one report (docs/API.md "corrected_value"): the correction is
// left out when the user doesn't say what's right, so the server records "wrong, value
// unknown" rather than a guess.
export function wrongFieldInput(
  draft: WrongFieldDraft,
  ids: { clientEventId: string; postingId: number; matchRunId: number },
): FeedbackInput {
  const base = { ...ids, kind: "wrong_field" as const };
  switch (draft.field) {
    case "track":
      return draft.tracks.length > 0
        ? { ...base, field: "track", correctedValue: draft.tracks }
        : { ...base, field: "track" };
    case "seniority":
      return draft.seniority === ""
        ? { ...base, field: "seniority" }
        : { ...base, field: "seniority", correctedValue: draft.seniority };
    case "remote_policy":
      return draft.remotePolicy === ""
        ? { ...base, field: "remote_policy" }
        : { ...base, field: "remote_policy", correctedValue: draft.remotePolicy };
    case "locations": {
      const locations = draft.locations
        .split(/[;\n]/)
        .map((place) => place.trim())
        .filter((place) => place !== "");
      return locations.length > 0
        ? { ...base, field: "locations", correctedValue: locations }
        : { ...base, field: "locations" };
    }
    case "salary":
      return { ...base, field: "salary" };
  }
}

type Outcome = { result: FeedbackResult; input: FeedbackInput } | null;

export function WrongFieldForm({
  postingId,
  matchRunId,
  action,
}: {
  postingId: number;
  matchRunId: number;
  action: FeedbackAction;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<WrongFieldDraft>(EMPTY_DRAFT);
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>(null);

  async function send(input: FeedbackInput) {
    setPending(true);
    const result = await runFeedback(action, input);
    setPending(false);
    setOutcome({ result, input });
    if (result.status === "saved") {
      setOpen(false);
      setDraft(EMPTY_DRAFT);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    void send(
      wrongFieldInput(draft, { clientEventId: crypto.randomUUID(), postingId, matchRunId }),
    );
  }

  const failure = outcome?.result.status === "error" ? outcome.result : null;

  return (
    <div className="text-sm">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={`${id}-form`}
        onClick={() => {
          setOpen(!open);
          setOutcome(null);
        }}
        className="inline-flex min-h-11 items-center rounded-control px-2 text-muted underline underline-offset-2 hover:text-ink"
      >
        Report a wrong field
      </button>
      {outcome?.result.status === "saved" ? (
        <p role="status" className="text-accent-strong">
          Thanks, reported. It helps us check the extraction.
        </p>
      ) : null}
      {open ? (
        <form
          id={`${id}-form`}
          onSubmit={submit}
          className="mt-2 space-y-3 rounded-control border border-line p-3"
        >
          <div>
            <label htmlFor={`${id}-field`} className="block font-medium">
              Which field is wrong?
            </label>
            <select
              id={`${id}-field`}
              value={draft.field}
              onChange={(event) => setDraft({ ...draft, field: event.target.value as CardField })}
              className={`mt-1 ${inputClass}`}
            >
              {CARD_FIELDS.map((field) => (
                <option key={field} value={field}>
                  {CARD_FIELD_LABEL[field]}
                </option>
              ))}
            </select>
          </div>
          <Correction id={id} draft={draft} setDraft={setDraft} />
          <button
            type="submit"
            disabled={pending}
            className="inline-flex min-h-11 items-center rounded-control border border-accent px-3 font-medium text-accent-strong disabled:opacity-50"
          >
            {pending ? "Sending…" : "Send report"}
          </button>
        </form>
      ) : null}
      {failure !== null && outcome !== null ? (
        <div role="alert" className="mt-1 text-danger-ink">
          {failure.message}{" "}
          {failure.signedOut ? (
            <Link href="/sign-in" className="font-medium underline">
              Sign in again
            </Link>
          ) : null}
          {failure.retryable ? (
            <button
              type="button"
              onClick={() => void send(outcome.input)}
              className="font-medium underline"
            >
              Try again
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

// The optional "what's right" part, shaped like the field's value. Blank means "I don't know".
function Correction({
  id,
  draft,
  setDraft,
}: {
  id: string;
  draft: WrongFieldDraft;
  setDraft: (draft: WrongFieldDraft) => void;
}) {
  switch (draft.field) {
    case "track":
      return (
        <CheckboxGroup
          legend="Right track (optional)"
          options={TRACKS}
          labels={TRACK_LABEL}
          selected={draft.tracks}
          onChange={(tracks) => setDraft({ ...draft, tracks })}
        />
      );
    case "seniority":
      return (
        <OptionalSelect
          id={`${id}-seniority`}
          label="Right seniority (optional)"
          value={draft.seniority}
          options={SENIORITIES}
          labels={SENIORITY_LABEL}
          onChange={(seniority) => setDraft({ ...draft, seniority })}
        />
      );
    case "remote_policy":
      return (
        <OptionalSelect
          id={`${id}-remote`}
          label="Right remote policy (optional)"
          value={draft.remotePolicy}
          options={REMOTE_POLICIES}
          labels={REMOTE_LABEL}
          onChange={(remotePolicy) => setDraft({ ...draft, remotePolicy })}
        />
      );
    case "locations":
      return (
        <div>
          <label htmlFor={`${id}-locations`} className="block font-medium">
            Right locations (optional)
          </label>
          <p id={`${id}-locations-hint`} className="text-xs text-muted">
            Separate places with a semicolon, e.g. New York, NY; Remote (US).
          </p>
          <input
            id={`${id}-locations`}
            aria-describedby={`${id}-locations-hint`}
            value={draft.locations}
            onChange={(event) => setDraft({ ...draft, locations: event.target.value })}
            className={`mt-1 ${inputClass}`}
          />
        </div>
      );
    case "salary":
      return <p className="text-muted">We&apos;ll record that the pay shown is wrong.</p>;
  }
}

function OptionalSelect<V extends string>({
  id,
  label,
  value,
  options,
  labels,
  onChange,
}: {
  id: string;
  label: string;
  value: V | "";
  options: readonly V[];
  labels: Record<V, string>;
  onChange: (value: V | "") => void;
}) {
  return (
    <div>
      <label htmlFor={id} className="block font-medium">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value as V | "")}
        className={`mt-1 ${inputClass}`}
      >
        <option value="">I don&apos;t know</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {labels[option]}
          </option>
        ))}
      </select>
    </div>
  );
}
