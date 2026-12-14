import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
vi.mock("@/lib/api/client", () => ({
  authHeaders: async () => ({ Authorization: "Bearer session-token" }),
}));

const { POST } = await import("./route");

const fetchMock = vi.fn<typeof fetch>();

function call(postingId: string, headers: Record<string, string> = {}, base = "http://web.test") {
  const request = new Request(`${base}/api/learn/${postingId}`, {
    method: "POST",
    headers,
  });
  return POST(request, { params: Promise.resolve({ postingId }) });
}

beforeEach(() => {
  vi.stubEnv("JOBRADAR_API_URL", "http://api.test");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

describe("POST /api/learn/[postingId]", () => {
  it("proxies the text stream with the caller's identity and the cache header", async () => {
    fetchMock.mockResolvedValue(
      new Response("Learn evals [¶6].", {
        status: 200,
        headers: { "content-type": "text/plain; charset=utf-8", "x-learn-cache": "hit" },
      }),
    );
    const response = await call("42");
    expect(response.status).toBe(200);
    expect(response.headers.get("x-learn-cache")).toBe("hit");
    expect(response.headers.get("content-type")).toBe("text/plain; charset=utf-8");
    expect(await response.text()).toBe("Learn evals [¶6].");

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(String(url)).toBe("http://api.test/me/postings/42/learn");
    expect(init?.method).toBe("POST");
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer session-token");
  });

  it("passes API errors through as JSON with their status", async () => {
    fetchMock.mockResolvedValue(Response.json({ detail: "posting not found" }, { status: 404 }));
    const response = await call("42");
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ detail: "posting not found" });
  });

  it("answers 502 when the API is unreachable", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    expect((await call("42")).status).toBe(502);
  });

  it("rejects a bad id and cross-site callers without calling the API", async () => {
    expect((await call("abc")).status).toBe(404);
    expect((await call("0")).status).toBe(404);
    expect((await call("42", { origin: "https://evil.example" })).status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("judges same-origin by the host the browser addressed, not the server's own URL", async () => {
    // `next start` reports request.url as localhost while the browser is on 127.0.0.1,
    // and a deploy proxy forwards to an internal address (found in the 2026-12-14 e2e run).
    fetchMock.mockImplementation(async () => new Response("ok [¶2]", { status: 200 }));
    const local = { origin: "http://127.0.0.1:3000", host: "127.0.0.1:3000" };
    expect((await call("42", local, "http://localhost:3000")).status).toBe(200);
    const proxied = {
      origin: "https://jobradar.example",
      host: "10.0.0.5:3000",
      "x-forwarded-host": "jobradar.example",
    };
    expect((await call("42", proxied, "http://10.0.0.5:3000")).status).toBe(200);
    const evil = { origin: "https://evil.example", host: "127.0.0.1:3000" };
    expect((await call("42", evil, "http://localhost:3000")).status).toBe(403);
  });

  it("allows a same-origin caller", async () => {
    fetchMock.mockResolvedValue(new Response("ok [¶2]", { status: 200 }));
    expect((await call("42", { origin: "http://web.test" })).status).toBe(200);
  });
});
