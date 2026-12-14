import "server-only";

import { unstable_rethrow } from "next/navigation";
import { connection } from "next/server";
import { z } from "zod";

import { readSessionToken } from "@/lib/auth/session";

import { camelizeKeys, snakeizeKeys } from "./case";
import { apiBaseUrl, devProfileName } from "./config";
import { ApiError, parseErrorDetail } from "./errors";
import {
  Feed,
  type FeedbackKind,
  FeedbackRecord,
  type FactField,
  MagicLinkAccepted,
  MarketSkills,
  PostingDetail,
  Profile,
  Session,
  type MatchFilters,
  type ProfileFacts,
} from "./schemas";

export { ApiError } from "./errors";

// A slow API should show the error page, not hang the request.
const REQUEST_TIMEOUT_MS = 10_000;
// Resume extraction is an LLM call on the API side: give it longer before giving up.
const RESUME_TIMEOUT_MS = 60_000;

// THE auth seam on the web side (D-039). Every API call gets its identity from here and
// nowhere else. Exported and async because it awaits `cookies()`; other modules (route
// handlers that proxy a stream) take their identity from here too.
// The session cookie (magic-link sign-in, D-055) wins. Without one, the dev stub's
// X-Dev-Profile keeps local development against `JOBRADAR_AUTH_MODE=dev_header` working;
// an API in session mode ignores that header, so in production it changes nothing.
export async function authHeaders(): Promise<Record<string, string>> {
  const session = await readSessionToken();
  if (session !== undefined) return { Authorization: `Bearer ${session}` };
  const profile = devProfileName();
  return profile === undefined ? {} : { "X-Dev-Profile": profile };
}

type Method = "GET" | "POST" | "PATCH";

type RequestInit = {
  method?: Method;
  body?: unknown;
  timeoutMs?: number;
  // Who the call is made as: the signed-in user (default), nobody (the /auth routes that
  // run before there is a session), or an explicit session token (right after sign-in,
  // before the browser has sent the new cookie back).
  auth?: "current" | "none" | { sessionToken: string };
};

async function identityHeaders(auth: RequestInit["auth"]): Promise<Record<string, string>> {
  if (auth === "none") return {};
  if (auth === undefined || auth === "current") return authHeaders();
  return { Authorization: `Bearer ${auth.sessionToken}` };
}

// The HTTP exchange without reading a success body: non-2xx and network failures become
// ApiError. Callers parse the body (request) or ignore it (204s).
async function send(path: string, init: RequestInit): Promise<Response> {
  // Marks the calling route as dynamic: data is per-request, never baked in at build time.
  await connection();
  const url = new URL(path, apiBaseUrl());
  const hasBody = init.body !== undefined;
  let response: Response;
  try {
    response = await fetch(url, {
      method: init.method ?? "GET",
      headers: {
        accept: "application/json",
        ...(hasBody ? { "content-type": "application/json" } : {}),
        ...(await identityHeaders(init.auth)),
      },
      body: hasBody ? JSON.stringify(snakeizeKeys(init.body)) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(init.timeoutMs ?? REQUEST_TIMEOUT_MS),
    });
  } catch (cause) {
    // String(cause) is a network/timeout message; the request body never appears in it.
    throw new ApiError(`API unreachable: ${String(cause)}`, path, null);
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    throw new ApiError(
      `API returned ${response.status}`,
      path,
      response.status,
      parseErrorDetail(body),
    );
  }
  return response;
}

async function request<S extends z.ZodType>(
  path: string,
  schema: S,
  init: RequestInit = {},
): Promise<z.infer<S>> {
  const response = await send(path, init);
  const parsed = schema.safeParse(camelizeKeys(await response.json()));
  if (!parsed.success) {
    // Paths and messages only: never echo the payload, which can hold profile data.
    throw new ApiError(
      `API response did not match schema:\n${z.prettifyError(parsed.error)}`,
      path,
      response.status,
    );
  }
  return parsed.data;
}

// --- reads (server components) -------------------------------------------------------

export const SIGNED_OUT = Symbol("signed-out");
export type SignedOut = typeof SIGNED_OUT;

// Pages render a "sign in" state on 401 instead of the error page: being signed out is a
// normal state, not a failure. Every other error still reaches the route's error.tsx.
export async function unlessSignedOut<T>(load: Promise<T>): Promise<T | SignedOut> {
  try {
    return await load;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return SIGNED_OUT;
    throw error;
  }
}

// `sessionToken` reads the profile as a just-signed-in user (see RequestInit.auth).
export async function getProfile(sessionToken?: string): Promise<Profile> {
  return request("/me/profile", Profile, {
    auth: sessionToken === undefined ? "current" : { sessionToken },
  });
}

export async function getFeed(matchRunId?: number): Promise<Feed> {
  const query =
    matchRunId === undefined ? "" : `?${new URLSearchParams({ match_run_id: String(matchRunId) })}`;
  return request(`/me/feed${query}`, Feed);
}

// null on 404: the posting doesn't exist, or the match run isn't mine / doesn't contain it.
export async function getPosting(id: number, matchRunId?: number): Promise<PostingDetail | null> {
  const query =
    matchRunId === undefined ? "" : `?${new URLSearchParams({ match_run_id: String(matchRunId) })}`;
  try {
    return await request(`/postings/${id}${query}`, PostingDetail);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export async function getMarketSkills(): Promise<MarketSkills> {
  return request("/market/skills", MarketSkills);
}

// --- writes (Server Actions only) ----------------------------------------------------

// Each part given is replaced whole (docs/API.md), so callers send the full edited object.
export async function updateProfile(
  update: { facts: ProfileFacts } | { filters: MatchFilters } | { digestEnabled: boolean },
): Promise<Profile> {
  return request("/me/profile", Profile, { method: "PATCH", body: update });
}

// Replaces the extracted facts, the user's edits included; filters are kept.
export async function uploadResume(resumeText: string): Promise<Profile> {
  return request("/me/profile/resume", Profile, {
    method: "POST",
    body: { resumeText },
    timeoutMs: RESUME_TIMEOUT_MS,
  });
}

// --- auth (D-055) ---------------------------------------------------------------------

// Always 202 for a well-formed address, account or not; errors are 422, 429, 503 (and 404
// when the API isn't in session mode).
export async function requestMagicLink(email: string): Promise<MagicLinkAccepted> {
  return request("/auth/magic-link", MagicLinkAccepted, {
    method: "POST",
    body: { email },
    auth: "none",
  });
}

// Uses the link up: call it only from a user's explicit click, never on a GET.
export async function verifyMagicLink(token: string): Promise<Session> {
  return request("/auth/verify", Session, { method: "POST", body: { token }, auth: "none" });
}

// 204 even when the session was already gone.
export async function signOut(sessionToken: string): Promise<void> {
  await send("/auth/sign-out", { method: "POST", auth: { sessionToken } });
}

// --- feedback (D-037) ---------------------------------------------------------------

export type FeedbackBody = {
  clientEventId: string;
  postingId: number;
  matchRunId?: number | null;
  kind: FeedbackKind;
  source: "card" | "email" | "posting_page";
  field?: FactField;
  // Absent: "wrong, I don't know the right value". Present (even null): the right value.
  correctedValue?: unknown;
};

export async function postFeedback(body: FeedbackBody): Promise<FeedbackRecord> {
  return request("/feedback", FeedbackRecord, { method: "POST", body });
}

// Skill code -> display name, from the market endpoint (it carries the taxonomy names).
// Names are decoration: if the call fails the page still renders, showing bare codes.
export async function getSkillNames(): Promise<ReadonlyMap<string, string>> {
  try {
    const market = await getMarketSkills();
    return new Map(market.skills.map((skill) => [skill.code, skill.name]));
  } catch (error) {
    // Next signals "render this route dynamically" by throwing; that must pass through.
    unstable_rethrow(error);
    // Path and status only; never the payload.
    const where =
      error instanceof ApiError ? `${error.path} (${error.status ?? "unreachable"})` : "";
    console.warn(`skill names unavailable, showing codes ${where}`);
    return new Map();
  }
}
