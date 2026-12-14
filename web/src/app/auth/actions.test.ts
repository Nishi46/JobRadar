import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import { LINK_EXPIRED, VERIFY_IDLE } from "@/lib/auth-form";
import { profile } from "@/test/fixtures";

const client = vi.hoisted(() => ({
  getProfile: vi.fn(),
  signOut: vi.fn(),
  verifyMagicLink: vi.fn(),
}));
const session = vi.hoisted(() => ({
  clearSessionCookie: vi.fn(),
  readSessionToken: vi.fn(),
  setSessionCookie: vi.fn(),
}));

// redirect() throws in Next; the stand-in throws a recognisable error the same way.
class Redirect extends Error {
  constructor(readonly to: string) {
    super(`redirect ${to}`);
  }
}

vi.mock("@/lib/api/client", async () => ({
  ...client,
  ApiError: (await import("@/lib/api/errors")).ApiError,
}));
vi.mock("@/lib/auth/session", () => session);
vi.mock("next/navigation", () => ({
  redirect: (to: string) => {
    throw new Redirect(to);
  },
  unstable_rethrow: () => undefined,
}));

const { signOutAction, verifyAction } = await import("./actions");

const SESSION = { sessionToken: "s1", expiresAt: "2027-01-13T10:00:00Z" };

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

describe("verifyAction", () => {
  it("sets the cookie and sends a new account (no resume) to /profile", async () => {
    client.verifyMagicLink.mockResolvedValue(SESSION);
    client.getProfile.mockResolvedValue(profile({ has_resume: false }));
    await expect(verifyAction(VERIFY_IDLE, { token: "tok" })).rejects.toEqual(
      new Redirect("/profile"),
    );
    expect(client.verifyMagicLink).toHaveBeenCalledWith("tok");
    expect(session.setSessionCookie).toHaveBeenCalledWith("s1", "2027-01-13T10:00:00Z");
    expect(client.getProfile).toHaveBeenCalledWith("s1");
  });

  it("sends a user with a resume to the feed", async () => {
    client.verifyMagicLink.mockResolvedValue(SESSION);
    client.getProfile.mockResolvedValue(profile({ has_resume: true }));
    await expect(verifyAction(VERIFY_IDLE, { token: "tok" })).rejects.toEqual(new Redirect("/"));
  });

  it("still signs in, landing on the feed, when the profile lookup fails", async () => {
    client.verifyMagicLink.mockResolvedValue(SESSION);
    client.getProfile.mockRejectedValue(new ApiError("boom", "/me/profile", 500));
    await expect(verifyAction(VERIFY_IDLE, { token: "tok" })).rejects.toEqual(new Redirect("/"));
    expect(session.setSessionCookie).toHaveBeenCalled();
  });

  it.each([401, 422])("maps %s to the expired-link state without a cookie", async (status) => {
    client.verifyMagicLink.mockRejectedValue(new ApiError("no", "/auth/verify", status));
    await expect(verifyAction(VERIFY_IDLE, { token: "tok" })).resolves.toEqual({
      status: "expired",
      message: LINK_EXPIRED,
    });
    expect(session.setSessionCookie).not.toHaveBeenCalled();
  });

  it.each([
    [null, /couldn't reach the server/],
    [404, /isn't turned on/],
    [500, /went wrong on our side/],
  ])("maps %s to a retryable error", async (status, message) => {
    client.verifyMagicLink.mockRejectedValue(new ApiError("no", "/auth/verify", status));
    const state = await verifyAction(VERIFY_IDLE, { token: "tok" });
    expect(state.status).toBe("error");
    expect(state.status === "error" && state.message).toMatch(message);
  });

  it("rejects a malformed payload without calling the API", async () => {
    const state = await verifyAction(VERIFY_IDLE, { token: "" });
    expect(state.status).toBe("error");
    expect(client.verifyMagicLink).not.toHaveBeenCalled();
  });
});

describe("signOutAction", () => {
  it("revokes the session, clears the cookie and goes to /sign-in", async () => {
    session.readSessionToken.mockResolvedValue("s1");
    client.signOut.mockResolvedValue(undefined);
    await expect(signOutAction()).rejects.toEqual(new Redirect("/sign-in"));
    expect(client.signOut).toHaveBeenCalledWith("s1");
    expect(session.clearSessionCookie).toHaveBeenCalled();
  });

  it("clears the cookie even when the API call fails", async () => {
    session.readSessionToken.mockResolvedValue("s1");
    client.signOut.mockRejectedValue(new ApiError("down", "/auth/sign-out", null));
    await expect(signOutAction()).rejects.toEqual(new Redirect("/sign-in"));
    expect(session.clearSessionCookie).toHaveBeenCalled();
  });

  it("skips the API without a session", async () => {
    session.readSessionToken.mockResolvedValue(undefined);
    await expect(signOutAction()).rejects.toEqual(new Redirect("/sign-in"));
    expect(client.signOut).not.toHaveBeenCalled();
  });
});
