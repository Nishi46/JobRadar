import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { SignInState } from "@/lib/auth-form";

import { type SignInAction, SignInForm } from "./sign-in-form";

function setup(result: SignInState) {
  const action = vi.fn<SignInAction>(async () => result);
  render(<SignInForm action={action} />);
  const input = screen.getByRole("textbox", { name: "Email address" });
  const submit = screen.getByRole("button", { name: "Email me a sign-in link" });
  return { action, input, submit };
}

describe("SignInForm", () => {
  it("sends the trimmed address and shows the check-your-email status", async () => {
    const { action, input, submit } = setup({ status: "sent", message: "Check your email." });
    expect(submit).toBeDisabled();
    fireEvent.change(input, { target: { value: "  synthetic@example.com " } });
    fireEvent.click(submit);
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Check your email."));
    expect(action).toHaveBeenCalledWith({ status: "idle" }, { email: "synthetic@example.com" });
  });

  it("ties a 422 to the input and keeps what was typed", async () => {
    const { input, submit } = setup({ status: "error", message: "Not an email.", field: true });
    fireEvent.change(input, { target: { value: "synthetic@example" } });
    fireEvent.click(submit);
    await waitFor(() => expect(input).toHaveAttribute("aria-invalid", "true"));
    expect(input).toHaveAccessibleDescription("Not an email.");
    expect(input).toHaveValue("synthetic@example");
  });

  it("shows a form-level error for a rate limit", async () => {
    const { input, submit } = setup({
      status: "error",
      message: "Too many sign-in links for this address. Try again in 15 minutes.",
      field: false,
    });
    fireEvent.change(input, { target: { value: "synthetic@example.com" } });
    fireEvent.click(submit);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/15 minutes/));
    expect(input).not.toHaveAttribute("aria-invalid");
  });
});
