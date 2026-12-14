import "server-only";

import { unstable_rethrow } from "next/navigation";
import { connection } from "next/server";
import { z } from "zod";

import { camelizeKeys, snakeizeKeys } from "./case";
import { apiBaseUrl, devProfileName } from "./config";
import { ApiError, parseErrorDetail } from "./errors";
import {
  Feed,
  MarketSkills,
  PostingDetail,
  Profile,
  type MatchFilters,
  type ProfileFacts,
} from "./schemas";

export { ApiError } from "./errors";

// A slow API should show the error page, not hang the request.
const REQUEST_TIMEOUT_MS = 10_000;
// Resume extraction is an LLM call on the API side: give it longer before giving up.
const RESUME_TIMEOUT_MS = 60_000;

// THE auth seam on the web side (D-039). Every API call gets its identity from here and
// nowhere else, so magic-link sign-in replaces this one function (forward the session
// cookie instead of the dev header) without touching any caller.
function authHeaders(): Record<string, string> {
  const profile = devProfileName();
  return profile === undefined ? {} : { "X-Dev-Profile": profile };
}

type Method = "GET" | "POST" | "PATCH";

async function request<S extends z.ZodType>(
  path: string,
  schema: S,
  init: { method?: Method; body?: unknown; timeoutMs?: number } = {},
): Promise<z.infer<S>> {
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
        ...authHeaders(),
      },
      body: hasBody ? JSON.stringify(snakeizeKeys(init.body)) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(init.timeoutMs ?? REQUEST_TIMEOUT_MS),
    });
  } catch (cause) {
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

export async function getProfile(): Promise<Profile> {
  return request("/me/profile", Profile);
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
  update: { facts: ProfileFacts } | { filters: MatchFilters },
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
