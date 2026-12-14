// Synthetic API payloads, snake_case as FastAPI sends them (docs/API.md). No real postings
// or profiles: CLAUDE.md keeps personal data and employer text out of fixtures.

import { camelizeKeys } from "@/lib/api/case";
import { Feed, MarketSkills, PostingDetail, Profile } from "@/lib/api/schemas";

const extraction = { prompt_name: "extract_posting", prompt_version: 4, model: "small-model" };

export function wireProfile(overrides: Record<string, unknown> = {}) {
  return {
    id: 7,
    name: "synthetic-user",
    facts: { skills: ["PY", "EVALS"], tracks: ["product"], seniority: "mid", years_experience: 4 },
    filters: {
      tracks: ["product", "platform"],
      seniorities: ["mid", "senior"],
      locations: ["New York, NY"],
      remote_ok: true,
      min_pay_usd: 150000,
    },
    has_resume: true,
    digest_enabled: true,
    created_at: "2026-12-01T09:00:00Z",
    updated_at: "2026-12-02T10:30:00.123456+00:00",
    ...overrides,
  };
}

export function wireFeedItem(overrides: Record<string, unknown> = {}) {
  return {
    rank: 1,
    posting_id: 42,
    company: "Example AI",
    title: "Applied AI Engineer",
    url: "https://jobs.example.com/42",
    posting_status: "open",
    track: ["product", "forward_deployed"],
    seniority: "senior",
    remote_policy: "hybrid",
    locations: ["New York, NY"],
    display_salary: [
      {
        location: "New York, NY",
        min: 180000,
        max: 220000,
        currency: "USD",
        pay_type: "annual_base",
      },
    ],
    pay_source: "text",
    why: "Asks for evals and Python, both on your profile.",
    why_evidence: [3],
    skills_to_learn: ["RAG"],
    extraction,
    facts_fresh: true,
    my_feedback: null,
    ...overrides,
  };
}

export function wireFeed(overrides: Record<string, unknown> = {}) {
  return {
    match_run: {
      id: 11,
      created_at: "2026-12-10T06:00:00Z",
      status: "ok",
      candidates: 120,
      passed_filters: 18,
      reranked: 18,
      rerank: { prompt_name: "rerank", prompt_version: 2, model: "small-model" },
    },
    items: [wireFeedItem()],
    ...overrides,
  };
}

export function wirePosting(overrides: Record<string, unknown> = {}) {
  return {
    id: 42,
    company: "Example AI",
    title: "Applied AI Engineer",
    url: "https://jobs.example.com/42",
    status: "open",
    first_seen: "2026-12-03T12:00:00Z",
    closed_at: null,
    facts: {
      track: { value: ["product"], evidence: [0, 2] },
      seniority: { value: "senior", evidence: [2] },
      years_min: { value: 3, evidence: [2] },
      salary: {
        ranges: [
          { location: "", min: 180000, max: 220000, currency: "USD", pay_type: "annual_base" },
        ],
        evidence: 5,
      },
      locations: { value: ["New York, NY"], evidence: [0] },
      remote_policy: { value: "hybrid", evidence: [0] },
      visa_sponsorship: { value: "unstated", evidence: [] },
      required_skills: [
        { code: "PY", evidence: 3 },
        { code: "EVALS", evidence: 3 },
      ],
      preferred_skills: [{ code: "RAG", evidence: 4 }],
    },
    facts_fresh: true,
    display_salary: [
      { location: "", min: 180000, max: 220000, currency: "USD", pay_type: "annual_base" },
    ],
    pay_source: "text",
    extraction,
    evidence_paragraphs: [
      { id: 0, text: "Example AI · Applied AI Engineer · New York, NY (hybrid)" },
      { id: 2, text: "Synthetic paragraph about a senior product role, 3+ years." },
      { id: 3, text: "Synthetic paragraph asking for Python and evals." },
      { id: 4, text: "Synthetic paragraph: retrieval experience is a plus." },
      { id: 5, text: "Synthetic paragraph: $180,000 to $220,000 base." },
    ],
    match: null,
    my_feedback: null,
    ...overrides,
  };
}

export function wireMarket(overrides: Record<string, unknown> = {}) {
  return {
    total_postings: 200,
    skills: [
      { code: "RAG", name: "RAG, retrieval, vector DBs, embeddings", required: 30, preferred: 50 },
      { code: "PY", name: "Python", required: 120, preferred: 10 },
      { code: "SYSLANG", name: "Rust or C++", required: 1, preferred: 0 },
      { code: "VOICE", name: "Voice and multimodal", required: 0, preferred: 0 },
    ],
    ...overrides,
  };
}

// Parsed (camelCase) versions, as components receive them.
export const profile = (o?: Record<string, unknown>) => Profile.parse(camelizeKeys(wireProfile(o)));
export const feed = (o?: Record<string, unknown>) => Feed.parse(camelizeKeys(wireFeed(o)));
export const posting = (o?: Record<string, unknown>) =>
  PostingDetail.parse(camelizeKeys(wirePosting(o)));
export const market = (o?: Record<string, unknown>) =>
  MarketSkills.parse(camelizeKeys(wireMarket(o)));
