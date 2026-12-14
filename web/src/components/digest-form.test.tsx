import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DigestInput, type ActionState } from "@/lib/profile-form";
import { profile } from "@/test/fixtures";

import { DigestForm } from "./digest-form";
import type { FormAction } from "./use-form-action";

function setup(enabled: boolean, result: ActionState = { status: "success", message: "Saved." }) {
  const action = vi.fn<FormAction<DigestInput>>(async () => result);
  render(<DigestForm enabled={enabled} action={action} />);
  const checkbox = screen.getByRole("checkbox", { name: "Email me new matches" });
  const save = screen.getByRole("button", { name: "Save email setting" });
  return { action, checkbox, save };
}

describe("DigestForm", () => {
  it("reads digest_enabled from the API profile", () => {
    expect(profile().digestEnabled).toBe(true);
    expect(profile({ digest_enabled: false }).digestEnabled).toBe(false);
  });

  it("shows the saved setting and only lets you save a change", () => {
    const { checkbox, save } = setup(true);
    expect(checkbox).toBeChecked();
    expect(save).toBeDisabled();
    fireEvent.click(checkbox);
    expect(save).toBeEnabled();
    fireEvent.click(checkbox);
    expect(save).toBeDisabled();
  });

  it("turns the digest off", async () => {
    const { action, checkbox, save } = setup(true);
    fireEvent.click(checkbox);
    fireEvent.click(save);
    await waitFor(() => expect(action).toHaveBeenCalled());
    expect(action.mock.calls[0]?.[1]).toEqual({ enabled: false });
    expect(await screen.findByRole("status")).toHaveTextContent("Saved.");
  });

  it("turns it back on", async () => {
    const { action, checkbox, save } = setup(false);
    expect(checkbox).not.toBeChecked();
    fireEvent.click(checkbox);
    fireEvent.click(save);
    await waitFor(() => expect(action).toHaveBeenCalled());
    expect(action.mock.calls[0]?.[1]).toEqual({ enabled: true });
  });

  it("shows the server's error and keeps the unsaved choice", async () => {
    const { checkbox, save } = setup(true, {
      status: "error",
      message: "We couldn't save your profile.",
      details: [],
    });
    fireEvent.click(checkbox);
    fireEvent.click(save);
    expect(await screen.findByRole("alert")).toHaveTextContent("couldn't save");
    expect(checkbox).not.toBeChecked();
    expect(save).toBeEnabled();
  });
});

describe("DigestInput", () => {
  it("accepts only a boolean", () => {
    expect(DigestInput.safeParse({ enabled: false }).success).toBe(true);
    expect(DigestInput.safeParse({ enabled: "false" }).success).toBe(false);
    expect(DigestInput.safeParse({}).success).toBe(false);
  });
});
