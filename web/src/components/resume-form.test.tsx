import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ActionState, ResumeInput } from "@/lib/profile-form";
import { RESUME_MAX_CHARS } from "@/lib/profile-form";

import { ResumeForm } from "./resume-form";
import type { FormAction } from "./use-form-action";

const ok: ActionState = { status: "success", message: "Done. We read your resume." };

function setup(hasResume: boolean, result: ActionState = ok) {
  const action = vi.fn<FormAction<ResumeInput>>(async () => result);
  render(<ResumeForm hasResume={hasResume} action={action} />);
  const textarea = screen.getByRole("textbox", { name: /resume/ });
  const submit = screen.getByRole("button", { name: "Read my resume" });
  return { action, textarea, submit };
}

describe("ResumeForm", () => {
  it("counts characters and blocks blank or over-limit text", () => {
    const { textarea, submit } = setup(false);
    expect(submit).toBeDisabled();
    fireEvent.change(textarea, { target: { value: "Synthetic resume" } });
    expect(screen.getByText(/16 \/ 50,000 characters/)).toBeInTheDocument();
    expect(submit).toBeEnabled();
    fireEvent.change(textarea, { target: { value: "x".repeat(RESUME_MAX_CHARS + 5) } });
    expect(screen.getByText(/5 over the limit/)).toBeInTheDocument();
    expect(textarea).toHaveAttribute("aria-invalid", "true");
    expect(submit).toBeDisabled();
  });

  it("sends the text and clears it after a successful read", async () => {
    const { action, textarea, submit } = setup(false);
    fireEvent.change(textarea, { target: { value: "Synthetic resume" } });
    fireEvent.click(submit);
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/Done/));
    expect(action).toHaveBeenCalledWith({ status: "idle" }, { resumeText: "Synthetic resume" });
    expect(textarea).toHaveValue("");
  });

  it("requires confirming the replacement when a resume is already on file", () => {
    const { textarea, submit } = setup(true);
    expect(
      screen.getByText(/replaces your skills, tracks, seniority and years/),
    ).toBeInTheDocument();
    fireEvent.change(textarea, { target: { value: "Synthetic resume v2" } });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /Replace my current skills/ }));
    expect(submit).toBeEnabled();
  });

  it("shows a failed extraction as an alert and keeps the text for a retry", async () => {
    const failed: ActionState = {
      status: "error",
      message: "We couldn't read skills from your resume this time. Nothing was changed.",
      details: [],
    };
    const { textarea, submit } = setup(false, failed);
    fireEvent.change(textarea, { target: { value: "Synthetic resume" } });
    fireEvent.click(submit);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/Nothing was changed/));
    expect(textarea).toHaveValue("Synthetic resume");
  });

  it("shows the pending state while the server reads", async () => {
    let finish: (state: ActionState) => void = () => {};
    const action = vi.fn(() => new Promise<ActionState>((resolve) => (finish = resolve)));
    render(<ResumeForm hasResume={false} action={action} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Synthetic resume" } });
    fireEvent.click(screen.getByRole("button", { name: "Read my resume" }));
    const pending = await screen.findByRole("button", { name: "Reading your resume…" });
    expect(pending).toBeDisabled();
    finish(ok);
    await screen.findByRole("button", { name: "Read my resume" });
  });
});
