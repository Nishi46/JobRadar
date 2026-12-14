import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";

const postFeedback = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/client", () => ({ postFeedback }));

const { submitFeedbackAction } = await import("./actions");

const ID = "6f1c1f7e-8a43-4c4e-9d43-2a3f8f1f0b11";
const BASE = { clientEventId: ID, postingId: 42, matchRunId: 11 };

beforeEach(() => {
  vi.clearAllMocks();
});

describe("submitFeedbackAction", () => {
  it("posts a relevance click from a card", async () => {
    postFeedback.mockResolvedValue({});
    await expect(submitFeedbackAction({ ...BASE, kind: "good_match" })).resolves.toEqual({
      status: "saved",
    });
    expect(postFeedback).toHaveBeenCalledWith({ ...BASE, kind: "good_match", source: "card" });
  });

  it("keeps an explicit correction and omits a missing one", async () => {
    postFeedback.mockResolvedValue({});
    await submitFeedbackAction({ ...BASE, kind: "wrong_field", field: "seniority" });
    expect(postFeedback.mock.calls[0]?.[0]).not.toHaveProperty("correctedValue");
    await submitFeedbackAction({
      ...BASE,
      kind: "wrong_field",
      field: "track",
      correctedValue: ["research"],
    });
    expect(postFeedback.mock.calls[1]?.[0]).toMatchObject({ correctedValue: ["research"] });
  });

  it.each([
    { ...BASE, kind: "good_match", field: "track" }, // field is forbidden off wrong_field
    { ...BASE, kind: "wrong_field" }, // field is required for wrong_field
    { ...BASE, kind: "wrong_field", field: "track", correctedValue: [] }, // empty track list
    { ...BASE, kind: "wrong_field", field: "seniority", correctedValue: "intern" },
    { ...BASE, kind: "wrong_field", field: "salary", correctedValue: [] },
    { ...BASE, clientEventId: "not-a-uuid", kind: "applied" },
    { ...BASE, kind: "applied", source: "email" }, // source is the server action's call
  ])("rejects an invalid payload without calling the API (%#)", async (input) => {
    const result = await submitFeedbackAction(input);
    expect(result.status).toBe("error");
    expect(postFeedback).not.toHaveBeenCalled();
  });

  it.each([
    [401, { retryable: false, signedOut: true }],
    [404, { retryable: false, signedOut: false }],
    [409, { retryable: false, signedOut: false }],
    [422, { retryable: false, signedOut: false }],
    [null, { retryable: true, signedOut: false }],
    [503, { retryable: true, signedOut: false }],
  ])("maps %s", async (status, flags) => {
    postFeedback.mockRejectedValue(new ApiError("no", "/feedback", status));
    await expect(submitFeedbackAction({ ...BASE, kind: "applied" })).resolves.toMatchObject({
      status: "error",
      ...flags,
    });
  });
});
