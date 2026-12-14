import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FakeCookies } from "@/test/next-mocks";
import { wireProfile } from "@/test/fixtures";

const cookieStore = new FakeCookies();

vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({
  cookies: async () => cookieStore,
  headers: async () => new Headers(),
}));
vi.mock("next/server", () => ({ connection: async () => undefined }));

const {
  authHeaders,
  getProfile,
  postFeedback,
  requestMagicLink,
  signOut,
  updateProfile,
  verifyMagicLink,
} = await import("./client");
const { ApiError } = await import("./errors");

const fetchMock = vi.fn<typeof fetch>();

function jsonResponse(status: number, body: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function sentHeaders(call = 0): Record<string, string> {
  return fetchMock.mock.calls[call]?.[1]?.headers as Record<string, string>;
}

beforeEach(() => {
  cookieStore.jar.clear();
  vi.stubEnv("JOBRADAR_API_URL", "http://api.test");
  vi.stubEnv("JOBRADAR_DEV_PROFILE", "");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

describe("authHeaders", () => {
  it("sends the session cookie as a Bearer token", async () => {
    cookieStore.set("jr_session", "session-abc");
    expect(await authHeaders()).toEqual({ Authorization: "Bearer session-abc" });
  });

  it("prefers the session over the dev profile", async () => {
    vi.stubEnv("JOBRADAR_DEV_PROFILE", "dev-user");
    cookieStore.set("jr_session", "session-abc");
    expect(await authHeaders()).toEqual({ Authorization: "Bearer session-abc" });
  });

  it("falls back to the dev header without a cookie", async () => {
    vi.stubEnv("JOBRADAR_DEV_PROFILE", "dev-user");
    expect(await authHeaders()).toEqual({ "X-Dev-Profile": "dev-user" });
  });

  it("sends nothing when there is neither", async () => {
    expect(await authHeaders()).toEqual({});
  });

  it("treats an empty cookie as no session", async () => {
    vi.stubEnv("JOBRADAR_DEV_PROFILE", "dev-user");
    cookieStore.set("jr_session", "");
    expect(await authHeaders()).toEqual({ "X-Dev-Profile": "dev-user" });
  });
});

describe("auth calls", () => {
  it("asks for a magic link without any identity and snake_cases nothing odd", async () => {
    vi.stubEnv("JOBRADAR_DEV_PROFILE", "dev-user");
    cookieStore.set("jr_session", "old-session");
    fetchMock.mockResolvedValue(jsonResponse(202, { status: "sent", message: "ok" }));
    await requestMagicLink("someone@example.com");
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(String(url)).toBe("http://api.test/auth/magic-link");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify({ email: "someone@example.com" }));
    expect(sentHeaders()).not.toHaveProperty("Authorization");
    expect(sentHeaders()).not.toHaveProperty("X-Dev-Profile");
  });

  it("verifies a token and camelizes the session", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { session_token: "s1", expires_at: "2027-01-13T10:00:00Z" }),
    );
    await expect(verifyMagicLink("tok")).resolves.toEqual({
      sessionToken: "s1",
      expiresAt: "2027-01-13T10:00:00Z",
    });
    expect(sentHeaders()).not.toHaveProperty("Authorization");
  });

  it("surfaces a 401 from verify as an ApiError", async () => {
    fetchMock.mockResolvedValue(jsonResponse(401, { detail: "invalid or expired link" }));
    await expect(verifyMagicLink("tok")).rejects.toMatchObject({ status: 401 });
    await expect(verifyMagicLink("tok")).rejects.toBeInstanceOf(ApiError);
  });

  it("reads the profile with an explicit token right after sign-in", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, wireProfile()));
    await getProfile("fresh-session");
    expect(sentHeaders()).toMatchObject({ Authorization: "Bearer fresh-session" });
  });

  it("signs out with the bearer token and accepts an empty 204", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await expect(signOut("s1")).resolves.toBeUndefined();
    expect(sentHeaders()).toMatchObject({ Authorization: "Bearer s1" });
  });
});

describe("postFeedback", () => {
  it("sends the documented snake_case body as the current user", async () => {
    cookieStore.set("jr_session", "s1");
    fetchMock.mockResolvedValue(
      jsonResponse(201, {
        id: 1,
        client_event_id: "6f1c1f7e-8a43-4c4e-9d43-2a3f8f1f0b11",
        posting_id: 42,
        match_run_id: 11,
        kind: "wrong_field",
        source: "card",
        field: "remote_policy",
        shown_value: "hybrid",
        has_correction: true,
        corrected_value: "remote",
        extraction: null,
        rerank: null,
        created_at: "2026-12-14T10:00:00Z",
      }),
    );
    await postFeedback({
      clientEventId: "6f1c1f7e-8a43-4c4e-9d43-2a3f8f1f0b11",
      postingId: 42,
      matchRunId: 11,
      kind: "wrong_field",
      source: "card",
      field: "remote_policy",
      correctedValue: "remote",
    });
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      client_event_id: "6f1c1f7e-8a43-4c4e-9d43-2a3f8f1f0b11",
      posting_id: 42,
      match_run_id: 11,
      kind: "wrong_field",
      source: "card",
      field: "remote_policy",
      corrected_value: "remote",
    });
    expect(sentHeaders()).toMatchObject({ Authorization: "Bearer s1" });
  });
});

describe("updateProfile", () => {
  it("PATCHes the digest setting as digest_enabled and reads it back", async () => {
    cookieStore.set("jr_session", "s1");
    fetchMock.mockResolvedValue(jsonResponse(200, wireProfile({ digest_enabled: false })));
    const updated = await updateProfile({ digestEnabled: false });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(String(url)).toBe("http://api.test/me/profile");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body))).toEqual({ digest_enabled: false });
    expect(updated.digestEnabled).toBe(false);
  });
});
