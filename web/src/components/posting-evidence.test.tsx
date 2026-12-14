import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { posting } from "@/test/fixtures";

import { MatchSummary, PostingEvidence } from "./posting-evidence";

const names = new Map([
  ["PY", "Python"],
  ["EVALS", "Evals and quality measurement"],
]);

describe("PostingEvidence", () => {
  it("links each field's citations to its highlighted paragraph", () => {
    render(<PostingEvidence posting={posting()} skillNames={names} />);
    const seniority = screen.getByText("Seniority").closest("div");
    expect(seniority).not.toBeNull();
    const link = within(seniority as HTMLElement).getByRole("link", {
      name: "Evidence: paragraph 2",
    });
    expect(link).toHaveAttribute("href", "#para-2");
    const target = document.getElementById("para-2");
    expect(target).toHaveTextContent("Synthetic paragraph about a senior product role");
    expect(target?.className).toMatch(/target:bg-mark/);
  });

  it("labels paragraph 0 as the job board header and lists what each paragraph backs", () => {
    render(<PostingEvidence posting={posting()} skillNames={names} />);
    const header = document.getElementById("para-0");
    expect(header).toHaveTextContent("job board header");
    expect(header).toHaveTextContent("cited for Track, Locations, Remote");
    expect(document.getElementById("para-3")).toHaveTextContent("cited for Required skills");
  });

  it("cites each skill separately, by name", () => {
    render(<PostingEvidence posting={posting()} skillNames={names} />);
    const python = screen.getByText("Python").closest("li");
    expect(
      within(python as HTMLElement).getByRole("link", { name: "Evidence: paragraph 3" }),
    ).toBeInTheDocument();
    expect(screen.getByText("RAG")).toBeInTheDocument(); // no name known: the code
  });

  it("shows only cited paragraphs, none for stale facts", () => {
    render(
      <PostingEvidence
        posting={posting({ facts_fresh: false, evidence_paragraphs: [] })}
        skillNames={names}
      />,
    );
    expect(screen.getByText(/edited after we read it/)).toBeInTheDocument();
    expect(screen.getByText("No cited paragraphs to show.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Evidence:/ })).not.toBeInTheDocument();
    expect(screen.getByText("Senior")).toBeInTheDocument();
  });

  it("explains a posting without extracted fields", () => {
    render(<PostingEvidence posting={posting({ facts: null })} skillNames={names} />);
    expect(screen.getByRole("heading", { name: "No extracted fields yet" })).toBeInTheDocument();
  });
});

describe("MatchSummary", () => {
  it("renders nothing without a match context", () => {
    const { container } = render(<MatchSummary posting={posting()} skillNames={names} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows rank and the why-note with its citation", () => {
    const withMatch = posting({
      match: {
        match_run_id: 11,
        rank: 3,
        why: "Strong evals overlap.",
        why_evidence: [3],
        skills_to_learn: [],
      },
    });
    render(<MatchSummary posting={withMatch} skillNames={names} />);
    expect(screen.getByRole("heading", { name: "Rank 3 in your feed" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Evidence: paragraph 3" })).toHaveAttribute(
      "href",
      "#para-3",
    );
  });
});
