import { describe, expect, it } from "vitest";

import { camelizeKeys, snakeizeKeys } from "./case";
import { Feed } from "./schemas";

// A synthetic wire payload, snake_case as the FastAPI backend sends it.
function wireFeed(overrides: Record<string, unknown> = {}) {
  return {
    profile: "synthetic-user",
    generated_at: "2026-12-01T09:00:00Z",
    items: [
      {
        posting_id: 42,
        rank: 1,
        company: "Example AI",
        title: "Applied AI Engineer",
        url: "https://jobs.example.com/42",
        tracks: ["product", "forward_deployed"],
        seniority: "senior",
        remote_policy: "hybrid",
        locations: ["New York, NY"],
        salary_ranges: [
          {
            location: "New York, NY",
            min: 180000,
            max: 220000,
            currency: "USD",
            pay_type: "annual_base",
          },
        ],
        why_matches: "Requires llm_apis and evals, both on your profile.",
        prompt_version: "extract_posting.v3",
        ...overrides,
      },
    ],
  };
}

describe("Feed schema at the API boundary", () => {
  it("accepts a camelized wire payload and keeps enum values as sent", () => {
    const feed = Feed.parse(camelizeKeys(wireFeed()));
    const item = feed.items[0];
    expect(item?.salaryRanges[0]?.payType).toBe("annual_base");
    expect(item?.tracks).toEqual(["product", "forward_deployed"]);
    expect(item?.whyMatches).toMatch(/llm_apis/);
  });

  it("rejects an unknown enum value instead of rendering it", () => {
    const result = Feed.safeParse(camelizeKeys(wireFeed({ seniority: "principal" })));
    expect(result.success).toBe(false);
    expect(result.error?.issues[0]?.path).toEqual(["items", 0, "seniority"]);
  });

  it("rejects a payload that was not camelized (snake_case keys are missing fields)", () => {
    expect(Feed.safeParse(wireFeed()).success).toBe(false);
  });
});

describe("key case conversion", () => {
  it("round-trips request keys and leaves values alone", () => {
    const body = { postingId: 7, kind: "not_relevant", field: "salary_ranges" };
    expect(snakeizeKeys(body)).toEqual({
      posting_id: 7,
      kind: "not_relevant",
      field: "salary_ranges",
    });
    expect(camelizeKeys(snakeizeKeys(body))).toEqual(body);
  });
});
