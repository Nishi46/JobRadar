import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { MyFeedback } from "@/lib/api/schemas";
import type { FeedbackAction, FeedbackResult } from "@/lib/feedback-form";

import { FeedbackButtons } from "./feedback-buttons";
import { EMPTY_DRAFT, type WrongFieldDraft, wrongFieldInput } from "./wrong-field-form";

const SAVED: FeedbackResult = { status: "saved" };
const UNREACHABLE: FeedbackResult = {
  status: "error",
  message: "We couldn't reach the server. Not saved.",
  retryable: true,
  signedOut: false,
};

let uuids = 0;

beforeEach(() => {
  uuids = 0;
  vi.spyOn(crypto, "randomUUID").mockImplementation(
    () =>
      `00000000-0000-4000-8000-00000000000${++uuids}` as `${string}-${string}-${string}-${string}-${string}`,
  );
});

afterEach(() => {
  vi.restoreAllMocks();
});

function setup(
  action: FeedbackAction,
  { initial = null, hasFields = true }: { initial?: MyFeedback | null; hasFields?: boolean } = {},
) {
  render(
    <FeedbackButtons
      postingId={42}
      matchRunId={11}
      title="Applied AI Engineer"
      initial={initial}
      hasFields={hasFields}
      action={action}
    />,
  );
  const group = within(screen.getByRole("group", { name: "Your feedback on Applied AI Engineer" }));
  return {
    good: group.getByRole("button", { name: "Good match" }),
    notRelevant: group.getByRole("button", { name: "Not relevant" }),
    applied: group.getByRole("button", { name: "Applied" }),
  };
}

// An action whose answer the test releases by hand, to look at the optimistic state.
function deferredAction() {
  let release: (result: FeedbackResult) => void = () => undefined;
  const action = vi.fn<FeedbackAction>(
    () =>
      new Promise((resolve) => {
        release = resolve;
      }),
  );
  return { action, release: (result: FeedbackResult) => release(result) };
}

describe("FeedbackButtons", () => {
  it("shows the saved verdict from the feed as pressed", () => {
    const { good, notRelevant, applied } = setup(vi.fn(), { initial: "applied" });
    expect(applied).toHaveAttribute("aria-pressed", "true");
    expect(good).toHaveAttribute("aria-pressed", "false");
    expect(notRelevant).toHaveAttribute("aria-pressed", "false");
  });

  it("presses at once, sends the documented payload, then announces the save", async () => {
    const { action, release } = deferredAction();
    const { good } = setup(action);
    fireEvent.click(good);
    expect(good).toHaveAttribute("aria-pressed", "true");
    expect(action).toHaveBeenCalledWith({
      clientEventId: "00000000-0000-4000-8000-000000000001",
      postingId: 42,
      matchRunId: 11,
      kind: "good_match",
    });
    await act(async () => release(SAVED));
    expect(screen.getByRole("status")).toHaveTextContent("Saved: Good match.");
    expect(good).toHaveAttribute("aria-pressed", "true");
  });

  it("rolls back to the previous verdict and explains a failure", async () => {
    const { action, release } = deferredAction();
    const { good, notRelevant } = setup(action, { initial: "good_match" });
    fireEvent.click(notRelevant);
    expect(notRelevant).toHaveAttribute("aria-pressed", "true");
    await act(async () => release(UNREACHABLE));
    expect(notRelevant).toHaveAttribute("aria-pressed", "false");
    expect(good).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("couldn't reach the server");
  });

  it("treats a thrown action as a retryable failure", async () => {
    const action = vi.fn<FeedbackAction>(async () => {
      throw new Error("network");
    });
    const { applied } = setup(action);
    fireEvent.click(applied);
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(applied).toHaveAttribute("aria-pressed", "false");
  });

  it("retries with the same client_event_id, so the server sees a replay", async () => {
    const action = vi
      .fn<FeedbackAction>()
      .mockResolvedValueOnce(UNREACHABLE)
      .mockResolvedValueOnce(SAVED);
    const { applied } = setup(action);
    fireEvent.click(applied);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Saved: Applied."));
    expect(action).toHaveBeenCalledTimes(2);
    expect(action.mock.calls[1]?.[0]).toEqual(action.mock.calls[0]?.[0]);
  });

  it("uses a new id for each new click", async () => {
    const action = vi.fn<FeedbackAction>(async () => SAVED);
    const { good, notRelevant } = setup(action);
    fireEvent.click(good);
    await screen.findByText("Saved: Good match.");
    fireEvent.click(notRelevant);
    await screen.findByText("Saved: Not relevant.");
    const ids = action.mock.calls.map(([input]) => input.clientEventId);
    expect(new Set(ids).size).toBe(2);
  });

  it("doesn't resend the verdict that's already saved, or click while one is in flight", async () => {
    const { action, release } = deferredAction();
    const { good, applied } = setup(action, { initial: "good_match" });
    fireEvent.click(good);
    expect(action).not.toHaveBeenCalled();
    fireEvent.click(applied);
    fireEvent.click(good);
    expect(action).toHaveBeenCalledTimes(1);
    expect(applied).toHaveAttribute("aria-disabled", "true");
    await act(async () => release(SAVED));
  });

  it("links to sign-in when the session has expired", async () => {
    const action = vi.fn<FeedbackAction>(async () => ({
      status: "error",
      message: "You're signed out, so this wasn't saved.",
      retryable: false,
      signedOut: true,
    }));
    const { good } = setup(action);
    fireEvent.click(good);
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("link", { name: "Sign in again" })).toHaveAttribute(
      "href",
      "/sign-in",
    );
    expect(within(alert).queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("hides the wrong-field report when there are no extracted fields", () => {
    setup(vi.fn(), { hasFields: false });
    expect(screen.queryByRole("button", { name: "Report a wrong field" })).not.toBeInTheDocument();
  });
});

describe("wrong-field report", () => {
  it("is a disclosure that sends the chosen field and an optional correction", async () => {
    const action = vi.fn<FeedbackAction>(async () => SAVED);
    setup(action);
    const toggle = screen.getByRole("button", { name: "Report a wrong field" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.change(screen.getByRole("combobox", { name: "Which field is wrong?" }), {
      target: { value: "remote_policy" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: /Right remote policy/ }), {
      target: { value: "remote" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));
    await screen.findByText(/Thanks, reported/);
    expect(action).toHaveBeenCalledWith({
      clientEventId: "00000000-0000-4000-8000-000000000001",
      postingId: 42,
      matchRunId: 11,
      kind: "wrong_field",
      field: "remote_policy",
      correctedValue: "remote",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("leaves the correction out when the user doesn't know it", async () => {
    const action = vi.fn<FeedbackAction>(async () => SAVED);
    setup(action);
    fireEvent.click(screen.getByRole("button", { name: "Report a wrong field" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Which field is wrong?" }), {
      target: { value: "seniority" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));
    await screen.findByText(/Thanks, reported/);
    expect(action.mock.calls[0]?.[0]).not.toHaveProperty("correctedValue");
  });

  it("builds each field's documented value shape", () => {
    const ids = { clientEventId: "id", postingId: 1, matchRunId: 2 };
    const build = (overrides: Partial<WrongFieldDraft>) =>
      wrongFieldInput({ ...EMPTY_DRAFT, ...overrides }, ids);
    expect(build({ field: "track", tracks: ["research"] })).toMatchObject({
      field: "track",
      correctedValue: ["research"],
    });
    expect(build({ field: "seniority", seniority: "staff_plus" })).toMatchObject({
      correctedValue: "staff_plus",
    });
    expect(build({ field: "locations", locations: "New York, NY; Remote (US) ;" })).toMatchObject({
      correctedValue: ["New York, NY", "Remote (US)"],
    });
    expect(build({ field: "track" })).not.toHaveProperty("correctedValue");
    expect(build({ field: "salary" })).toEqual({ ...ids, kind: "wrong_field", field: "salary" });
  });
});
