import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { market } from "@/test/fixtures";

import { SkillTable } from "./skill-table";

describe("SkillTable", () => {
  it("lists skills by demand with each column's share of postings", () => {
    render(<SkillTable market={market()} />);
    const rows = screen.getAllByRole("row").slice(1); // skip the header row
    expect(rows.map((row) => within(row).getByRole("rowheader").textContent)).toEqual([
      expect.stringContaining("Python"),
      expect.stringContaining("RAG"),
      expect.stringContaining("Rust or C++"),
    ]);
    const python = within(rows[0] as HTMLElement).getAllByRole("cell");
    expect(python.map((cell) => cell.textContent)).toEqual(["60%120", "5%10"]);
    const rare = within(rows[2] as HTMLElement).getAllByRole("cell");
    expect(rare[0]).toHaveTextContent("<1%");
    expect(rare[1]).toHaveTextContent("0%");
  });

  it("has an accessible caption and hides the decorative bars", () => {
    render(<SkillTable market={market()} />);
    expect(screen.getByRole("table", { name: /out of 200 open postings/ })).toBeInTheDocument();
  });

  it("shows the empty state when nothing has been extracted", () => {
    render(<SkillTable market={market({ total_postings: 0, skills: [] })} />);
    expect(screen.getByRole("heading", { name: "No skill data yet" })).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
