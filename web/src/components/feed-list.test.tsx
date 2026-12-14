import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { feed, wireFeedItem } from "@/test/fixtures";

import { FeedView } from "./feed-list";

describe("FeedView", () => {
  it("explains the never-matched state", () => {
    render(<FeedView feed={feed({ match_run: null, items: [] })} />);
    expect(screen.getByRole("heading", { level: 1, name: "No matches yet" })).toBeInTheDocument();
    expect(screen.getByText(/hasn't run for your profile/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "profile" })).toHaveAttribute("href", "/profile");
  });

  it("says when a run had nothing pass the filters", () => {
    render(<FeedView feed={feed({ items: [] })} />);
    expect(
      screen.getByRole("heading", { name: "Nothing passed your filters" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: /Matched postings/ })).not.toBeInTheDocument();
  });

  it("renders a card with rank, fields, pay, why-note and both links", () => {
    render(
      <FeedView feed={feed()} skillNames={new Map([["RAG", "RAG, retrieval, vector DBs"]])} />,
    );
    const card = screen.getByRole("article", { name: "Applied AI Engineer" });
    const inCard = within(card);
    expect(inCard.getByLabelText("Rank 1")).toBeInTheDocument();
    expect(inCard.getByText("Example AI")).toBeInTheDocument();
    expect(inCard.getByText("Forward-deployed")).toBeInTheDocument();
    expect(inCard.getByText("Senior")).toBeInTheDocument();
    expect(inCard.getByText("Hybrid")).toBeInTheDocument();
    expect(inCard.getByText("$180K–$220K base · New York, NY")).toBeInTheDocument();
    expect(inCard.getByText(/Asks for evals and Python/)).toBeInTheDocument();
    expect(inCard.getByText("RAG, retrieval, vector DBs")).toBeInTheDocument();
    expect(inCard.getByRole("link", { name: /Original posting/ })).toHaveAttribute(
      "href",
      "https://jobs.example.com/42",
    );
    expect(inCard.getByRole("link", { name: "Applied AI Engineer" })).toHaveAttribute(
      "href",
      "/postings/42?match_run_id=11",
    );
  });

  it("warns when the run fell back to stage-1 order", () => {
    render(<FeedView feed={feed({ match_run: { ...feedRun(), status: "rerank_failed" } })} />);
    expect(screen.getByText(/ranking model failed on this run/)).toBeInTheDocument();
  });

  it("handles a closed posting with stale or missing fields", () => {
    const items = [
      wireFeedItem({ posting_status: "closed", facts_fresh: false }),
      wireFeedItem({
        rank: 2,
        posting_id: 43,
        title: "Agent Engineer",
        track: null,
        seniority: null,
        remote_policy: null,
        locations: null,
        display_salary: [],
        pay_source: null,
        why: null,
      }),
    ];
    render(<FeedView feed={feed({ items })} />);
    const first = within(screen.getByRole("article", { name: "Applied AI Engineer" }));
    expect(first.getByText("Closed")).toBeInTheDocument();
    expect(first.getByText(/changed after we read it/)).toBeInTheDocument();
    const second = within(screen.getByRole("article", { name: "Agent Engineer" }));
    expect(second.getByText(/couldn't extract fields/)).toBeInTheDocument();
  });

  it("never renders description text: only fields, the why-note and links", () => {
    const { container } = render(<FeedView feed={feed()} />);
    expect(container.textContent).not.toMatch(/Synthetic paragraph/);
  });
});

function feedRun() {
  return {
    id: 11,
    created_at: "2026-12-10T06:00:00Z",
    status: "ok",
    candidates: 120,
    passed_filters: 18,
    reranked: 18,
    rerank: null,
  };
}
