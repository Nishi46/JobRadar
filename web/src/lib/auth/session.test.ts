import { beforeEach, describe, expect, it, vi } from "vitest";

import { FakeCookies } from "@/test/next-mocks";

const cookieStore = new FakeCookies();
let requestHeaders = new Headers();

vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({
  cookies: async () => cookieStore,
  headers: async () => requestHeaders,
}));

const { clearSessionCookie, isPlainLocalhost, SESSION_COOKIE, setSessionCookie } =
  await import("./session");

beforeEach(() => {
  cookieStore.jar.clear();
  requestHeaders = new Headers();
});

describe("isPlainLocalhost", () => {
  it.each([
    ["localhost:3000", null, true],
    ["127.0.0.1:3000", "http", true],
    ["[::1]:3000", null, true],
    ["localhost:3000", "https", false],
    ["jobradar.example.com", "https", false],
    ["jobradar.example.com", null, false],
    [null, null, false],
  ])("%s (proto %s) -> %s", (host, proto, expected) => {
    expect(isPlainLocalhost(host, proto)).toBe(expected);
  });
});

describe("setSessionCookie", () => {
  it("sets an httpOnly, Secure, Lax cookie that expires with the session", async () => {
    requestHeaders = new Headers({ host: "jobradar.example.com", "x-forwarded-proto": "https" });
    await setSessionCookie("s1", "2027-01-13T10:00:00Z");
    expect(cookieStore.jar.get(SESSION_COOKIE)).toEqual({
      value: "s1",
      options: {
        httpOnly: true,
        secure: true,
        sameSite: "lax",
        path: "/",
        expires: new Date("2027-01-13T10:00:00Z"),
      },
    });
  });

  it("drops Secure only on plain-http localhost", async () => {
    requestHeaders = new Headers({ host: "localhost:3000" });
    await setSessionCookie("s1", "2027-01-13T10:00:00Z");
    expect(cookieStore.jar.get(SESSION_COOKIE)?.options).toMatchObject({ secure: false });
  });

  it("clears the cookie", async () => {
    cookieStore.set(SESSION_COOKIE, "s1");
    await clearSessionCookie();
    expect(cookieStore.has(SESSION_COOKIE)).toBe(false);
  });
});
