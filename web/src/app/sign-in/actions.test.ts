import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import { CHECK_EMAIL, SIGN_IN_IDLE } from "@/lib/auth-form";

const requestMagicLink = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/client", () => ({ requestMagicLink }));

const { requestMagicLinkAction } = await import("./actions");

const EMAIL = "synthetic@example.com";

beforeEach(() => {
  vi.clearAllMocks();
});

describe("requestMagicLinkAction", () => {
  it("shows the same check-your-email message for every accepted address", async () => {
    requestMagicLink.mockResolvedValue({ status: "sent", message: "from api" });
    await expect(requestMagicLinkAction(SIGN_IN_IDLE, { email: EMAIL })).resolves.toEqual({
      status: "sent",
      message: CHECK_EMAIL,
    });
    expect(requestMagicLink).toHaveBeenCalledWith(EMAIL);
  });

  it("rejects a malformed address before calling the API", async () => {
    const state = await requestMagicLinkAction(SIGN_IN_IDLE, { email: "not-an-email" });
    expect(state).toMatchObject({ status: "error", field: true });
    expect(requestMagicLink).not.toHaveBeenCalled();
  });

  it.each([
    [422, true, /doesn't look like an email/],
    [429, false, /Try again in 15 minutes/],
    [503, false, /couldn't send the email/],
    [404, false, /isn't turned on/],
    [null, false, /couldn't reach the server/],
    [500, false, /went wrong on our side/],
  ])("maps %s to a %s-level error", async (status, field, message) => {
    requestMagicLink.mockRejectedValue(new ApiError("no", "/auth/magic-link", status));
    const state = await requestMagicLinkAction(SIGN_IN_IDLE, { email: EMAIL });
    expect(state).toMatchObject({ status: "error", field });
    expect(state.status === "error" && state.message).toMatch(message);
  });

  it("never puts the address in the returned state", async () => {
    requestMagicLink.mockRejectedValue(new ApiError("no", "/auth/magic-link", 422));
    const state = await requestMagicLinkAction(SIGN_IN_IDLE, { email: EMAIL });
    expect(JSON.stringify(state)).not.toContain(EMAIL);
  });
});
