// Shared by the profile Server Actions (server) and the profile forms (browser): the input
// each action accepts, the state it returns, and how an API failure is worded for the user.
// Server Actions are public endpoints, so the actions re-validate with these schemas even
// though the forms only send well-formed values.

import { z } from "zod";

import { ApiError } from "./api/errors";
import { Seniority, Track } from "./api/schemas";

// Mirrors the API's limit. Counted in code points, like Python's len(), so an emoji counts
// once here and once there.
export const RESUME_MAX_CHARS = 50_000;

export function characterCount(text: string): number {
  return Array.from(text).length;
}

export const ResumeInput = z.object({
  resumeText: z
    .string()
    .refine((text) => text.trim() !== "", "Paste your resume first.")
    .refine(
      (text) => characterCount(text) <= RESUME_MAX_CHARS,
      `Resumes are limited to ${RESUME_MAX_CHARS.toLocaleString("en-US")} characters.`,
    ),
});

const NonNegativeInt = z.number().int().nonnegative();

export const FactsInput = z.object({
  skills: z.array(z.string().trim().min(1)).max(200),
  tracks: z.array(Track),
  seniority: Seniority,
  yearsExperience: NonNegativeInt.max(70).nullable(),
});

export const FiltersInput = z.object({
  tracks: z.array(Track),
  seniorities: z.array(Seniority),
  locations: z.array(z.string().trim().min(1)).max(50),
  remoteOk: z.boolean(),
  minPayUsd: NonNegativeInt.max(10_000_000).nullable(),
});

export const DigestInput = z.object({ enabled: z.boolean() });

export type ResumeInput = z.infer<typeof ResumeInput>;
export type FactsInput = z.infer<typeof FactsInput>;
export type FiltersInput = z.infer<typeof FiltersInput>;
export type DigestInput = z.infer<typeof DigestInput>;

export type ActionState =
  | { status: "idle" }
  | { status: "success"; message: string }
  | { status: "error"; message: string; details: string[] };

export const IDLE: ActionState = { status: "idle" };

export function invalidInput(error: z.ZodError): ActionState {
  return {
    status: "error",
    message: "Some values aren't valid.",
    details: error.issues.map((issue) => issue.message),
  };
}

// How an API failure reads in a form. Wording is per status, so nothing unexpected from
// the API (stack traces, payload echoes) is shown; 422 details are short validation
// messages about what the user just typed (e.g. an unknown skill code).
export function describeActionError(error: unknown, what: "resume" | "profile"): ActionState {
  if (!(error instanceof ApiError)) {
    return { status: "error", message: "Something went wrong. Please try again.", details: [] };
  }
  switch (error.status) {
    case null:
      return {
        status: "error",
        message:
          what === "resume"
            ? "We couldn't reach the server, or reading your resume took too long. Nothing was changed; please try again."
            : "We couldn't reach the server. Nothing was saved; please try again.",
        details: [],
      };
    case 401:
      return { status: "error", message: "You're signed out. Sign in and try again.", details: [] };
    case 422: {
      const detail = error.detail;
      const details =
        typeof detail === "string"
          ? [detail]
          : (detail ?? []).map((d) => (d.field ? `${d.field}: ${d.message}` : d.message));
      return { status: "error", message: "The server didn't accept these values.", details };
    }
    case 502:
      return {
        status: "error",
        message:
          "We couldn't read skills from your resume this time. Nothing was changed, and your text is still here, so you can try again in a moment.",
        details: [],
      };
    case 503:
      return {
        status: "error",
        message:
          what === "resume"
            ? "Reading resumes isn't available on this server right now. Nothing was changed."
            : "The server is unavailable right now. Nothing was saved; please try again later.",
        details: [],
      };
    default:
      return {
        status: "error",
        message: "Something went wrong on our side. Please try again.",
        details: [],
      };
  }
}
