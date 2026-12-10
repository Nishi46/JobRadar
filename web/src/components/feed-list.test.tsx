import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FeedList } from "./feed-list";

describe("FeedList", () => {
  it("shows the empty state when there are no matches", () => {
    render(<FeedList items={[]} />);
    expect(screen.getByRole("heading", { name: "No matches yet" })).toBeInTheDocument();
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });
});
