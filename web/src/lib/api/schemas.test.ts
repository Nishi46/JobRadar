import { describe, expect, it } from "vitest";

import { wireFeed, wireFeedItem, wireMarket, wirePosting, wireProfile } from "@/test/fixtures";

import { camelizeKeys, snakeizeKeys } from "./case";
import { Feed, MarketSkills, PostingDetail, Profile } from "./schemas";

const parse = <T>(schema: { safeParse: (v: unknown) => T }, wire: unknown) =>
  schema.safeParse(camelizeKeys(wire));

describe("GET /me/profile", () => {
  it("parses facts and filters, with microsecond timestamps", () => {
    const profile = Profile.parse(camelizeKeys(wireProfile()));
    expect(profile.facts.yearsExperience).toBe(4);
    expect(profile.filters.remoteOk).toBe(true);
    expect(profile.filters.minPayUsd).toBe(150000);
    expect(profile.hasResume).toBe(true);
  });

  it("accepts nulls for years and minimum pay", () => {
    const wire = wireProfile({
      facts: { skills: [], tracks: [], seniority: "unknown", years_experience: null },
    });
    expect(parse(Profile, wire).success).toBe(true);
  });

  it("rejects an unknown seniority", () => {
    const wire = wireProfile({
      facts: { skills: [], tracks: [], seniority: "principal", years_experience: null },
    });
    expect(parse(Profile, wire).success).toBe(false);
  });
});

describe("GET /me/feed", () => {
  it("parses a run and its items, keeping enum values and skill codes as sent", () => {
    const feed = Feed.parse(camelizeKeys(wireFeed()));
    expect(feed.matchRun?.passedFilters).toBe(18);
    const item = feed.items[0];
    expect(item?.track).toEqual(["product", "forward_deployed"]);
    expect(item?.displaySalary[0]?.payType).toBe("annual_base");
    expect(item?.skillsToLearn).toEqual(["RAG"]);
  });

  it("parses the never-matched feed", () => {
    const feed = Feed.parse(camelizeKeys({ match_run: null, items: [] }));
    expect(feed.matchRun).toBeNull();
  });

  it("accepts an item whose extraction failed (all fields null)", () => {
    const item = wireFeedItem({
      track: null,
      seniority: null,
      remote_policy: null,
      locations: null,
      display_salary: [],
      pay_source: null,
      why: null,
      extraction: null,
    });
    expect(parse(Feed, wireFeed({ items: [item] })).success).toBe(true);
  });

  it("rejects an unknown enum value instead of rendering it", () => {
    const result = Feed.safeParse(
      camelizeKeys(wireFeed({ items: [wireFeedItem({ seniority: "principal" })] })),
    );
    expect(result.success).toBe(false);
    expect(result.error?.issues[0]?.path).toEqual(["items", 0, "seniority"]);
  });

  it("rejects a payload that was not camelized (snake_case keys are missing fields)", () => {
    expect(Feed.safeParse(wireFeed()).success).toBe(false);
  });
});

describe("GET /postings/{id}", () => {
  it("parses facts with their evidence ids and the cited paragraphs", () => {
    const posting = PostingDetail.parse(camelizeKeys(wirePosting()));
    expect(posting.facts?.track.evidence).toEqual([0, 2]);
    expect(posting.facts?.salary.evidence).toBe(5);
    expect(posting.facts?.requiredSkills.map((s) => s.code)).toEqual(["PY", "EVALS"]);
    expect(posting.evidenceParagraphs.map((p) => p.id)).toEqual([0, 2, 3, 4, 5]);
  });

  it("parses a posting without facts and with a match context", () => {
    const wire = wirePosting({
      facts: null,
      evidence_paragraphs: [],
      match: { match_run_id: 11, rank: 2, why: null, why_evidence: [], skills_to_learn: [] },
    });
    const posting = PostingDetail.parse(camelizeKeys(wire));
    expect(posting.facts).toBeNull();
    expect(posting.match?.matchRunId).toBe(11);
  });

  it("rejects salary evidence given as a list (it is one id or null)", () => {
    const wire = wirePosting();
    const facts = { ...wire.facts, salary: { ranges: [], evidence: [5] } };
    expect(parse(PostingDetail, { ...wire, facts }).success).toBe(false);
  });
});

describe("GET /market/skills", () => {
  it("parses skill counts as a list", () => {
    const market = MarketSkills.parse(camelizeKeys(wireMarket()));
    expect(market.totalPostings).toBe(200);
    expect(market.skills[0]).toEqual({
      code: "RAG",
      name: "RAG, retrieval, vector DBs, embeddings",
      required: 30,
      preferred: 50,
    });
  });

  it("rejects a negative count", () => {
    const wire = wireMarket({
      skills: [{ code: "PY", name: "Python", required: -1, preferred: 0 }],
    });
    expect(parse(MarketSkills, wire).success).toBe(false);
  });
});

describe("key case conversion", () => {
  it("round-trips request keys and leaves values alone", () => {
    const body = { resumeText: "x", filters: { remoteOk: true, minPayUsd: null } };
    expect(snakeizeKeys(body)).toEqual({
      resume_text: "x",
      filters: { remote_ok: true, min_pay_usd: null },
    });
    expect(camelizeKeys(snakeizeKeys(body))).toEqual(body);
  });
});
