import "server-only";

import { connection } from "next/server";
import { z } from "zod";

import { camelizeKeys, snakeizeKeys } from "./case";
import { apiBaseUrl } from "./config";
import { Feed, FeedbackRequest, MarketSkills, PostingDetail, Profile } from "./schemas";

// PLACEHOLDER PATHS: align with docs/API.md once the FastAPI routes are final.

// A slow API should show the error page, not hang the request.
const REQUEST_TIMEOUT_MS = 10_000;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly path: string,
    readonly status: number | null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<S extends z.ZodType>(
  path: string,
  schema: S,
  init: { method?: "GET" | "POST"; body?: unknown } = {},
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
      },
      body: hasBody ? JSON.stringify(snakeizeKeys(init.body)) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (cause) {
    throw new ApiError(`API unreachable: ${String(cause)}`, path, null);
  }
  if (!response.ok) {
    throw new ApiError(`API returned ${response.status}`, path, response.status);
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

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

export async function getFeed(profile: string): Promise<Feed> {
  return request(`/feed?${new URLSearchParams({ profile })}`, Feed);
}

export async function getPosting(id: number): Promise<PostingDetail | null> {
  try {
    return await request(`/postings/${id}`, PostingDetail);
  } catch (error) {
    if (isNotFound(error)) return null;
    throw error;
  }
}

export async function getProfile(name: string): Promise<Profile | null> {
  try {
    return await request(`/profiles/${encodeURIComponent(name)}`, Profile);
  } catch (error) {
    if (isNotFound(error)) return null;
    throw error;
  }
}

export async function getMarketSkills(): Promise<MarketSkills> {
  return request("/market/skills", MarketSkills);
}

export async function sendFeedback(feedback: FeedbackRequest): Promise<void> {
  await request("/feedback", z.unknown(), {
    method: "POST",
    body: FeedbackRequest.parse(feedback),
  });
}
