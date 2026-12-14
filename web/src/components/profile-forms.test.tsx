import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ActionState, FactsInput, FiltersInput } from "@/lib/profile-form";
import { profile } from "@/test/fixtures";

import { FiltersForm, parseLocations } from "./filters-form";
import { ProfileFactsForm } from "./profile-facts-form";
import type { FormAction } from "./use-form-action";

const known = [
  { code: "PY", name: "Python" },
  { code: "EVALS", name: "Evals and quality measurement" },
  { code: "RAG", name: "RAG, retrieval, vector DBs, embeddings" },
];

describe("ProfileFactsForm", () => {
  function setup(result: ActionState = { status: "success", message: "Saved." }) {
    const action = vi.fn<FormAction<FactsInput>>(async () => result);
    render(<ProfileFactsForm facts={profile().facts} knownSkills={known} action={action} />);
    return { action };
  }

  it("adds and removes skills, then saves the whole facts object", async () => {
    const { action } = setup();
    const skills = () => within(screen.getByRole("list", { name: "Your skills" }));
    expect(skills().getByText("Python")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox", { name: "Add a skill code" }), {
      target: { value: "rag" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(skills().getByText("RAG, retrieval, vector DBs, embeddings")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Remove Python" }));
    expect(skills().queryByText("Python")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save skills and experience" }));
    await waitFor(() => expect(action).toHaveBeenCalled());
    expect(action.mock.calls[0]?.[1]).toEqual({
      skills: ["EVALS", "RAG"],
      tracks: ["product"],
      seniority: "mid",
      yearsExperience: 4,
    });
  });

  it("marks a code no posting lists and refuses duplicates", () => {
    setup();
    const input = screen.getByRole("combobox", { name: "Add a skill code" });
    fireEvent.change(input, { target: { value: "py" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByText("PY is already on your list.")).toBeInTheDocument();
    fireEvent.change(input, { target: { value: "LANGCHAIN" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByText("(not seen in postings)")).toBeInTheDocument();
  });

  it("shows the API's 422 for an unknown skill code", async () => {
    setup({
      status: "error",
      message: "The server didn't accept these values.",
      details: ["not in the skill taxonomy (docs/SKILLS.md): LANGCHAIN"],
    });
    fireEvent.click(screen.getByRole("button", { name: "Save skills and experience" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("LANGCHAIN");
  });

  it("blocks saving a non-numeric years value", () => {
    setup();
    fireEvent.change(screen.getByRole("textbox", { name: "Years of experience" }), {
      target: { value: "four" },
    });
    expect(screen.getByText(/Use a whole number/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save skills and experience" })).toBeDisabled();
  });
});

describe("FiltersForm", () => {
  it("parses locations one per line, trimmed and de-duplicated", () => {
    expect(parseLocations(" New York, NY \n\nNew York, NY\nRemote - US")).toEqual([
      "New York, NY",
      "Remote - US",
    ]);
  });

  it("saves the whole filters object", async () => {
    const action = vi.fn<FormAction<FiltersInput>>(async () => ({
      status: "success",
      message: "Filters saved.",
    }));
    render(<FiltersForm filters={profile().filters} action={action} />);
    const tracks = within(screen.getByRole("group", { name: /Tracks/ }));
    fireEvent.click(tracks.getByRole("checkbox", { name: "Research" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Include remote roles" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Minimum pay/ }), {
      target: { value: "$175,000" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save filters" }));
    await screen.findByRole("status");
    expect(action.mock.calls[0]?.[1]).toEqual({
      tracks: ["platform", "product", "research"],
      seniorities: ["mid", "senior"],
      locations: ["New York, NY"],
      remoteOk: false,
      minPayUsd: 175000,
    });
  });

  it("sends null for a blank minimum pay", async () => {
    const action = vi.fn<FormAction<FiltersInput>>(async () => ({
      status: "success",
      message: "Filters saved.",
    }));
    render(<FiltersForm filters={profile().filters} action={action} />);
    fireEvent.change(screen.getByRole("textbox", { name: /Minimum pay/ }), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save filters" }));
    await screen.findByRole("status");
    expect(action.mock.calls[0]?.[1]).toMatchObject({ minPayUsd: null });
  });
});
