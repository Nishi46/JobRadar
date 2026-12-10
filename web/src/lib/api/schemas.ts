// PLACEHOLDER CONTRACT. The FastAPI endpoints (pipeline/) are being written alongside this
// file, so every schema below is a best guess from docs/DESIGN.md §5 and the M4 plan, not
// the real contract. When docs/API.md lands, align this file with it field by field; it is
// the only file that describes API payloads.
//
// Schemas describe responses *after* client.ts has camelized the keys (D-042), so field
// names are camelCase here and snake_case on the wire (`salaryRanges` <- `salary_ranges`).
// Enum values are not converted and match the Python Literals in pipeline/src/jobradar/facts.py.
//
// z.object (not z.strictObject) on purpose: unknown keys are dropped, so the backend can add
// a field without breaking the UI. Missing or mistyped fields still fail loudly.

import { z } from "zod";

export const Track = z.enum([
  "platform",
  "product",
  "forward_deployed",
  "research",
  "other",
  "unknown",
]);
export const Seniority = z.enum(["junior", "mid", "senior", "staff_plus", "manager", "unknown"]);
export const RemotePolicy = z.enum(["onsite", "hybrid", "remote", "unknown"]);
export const Visa = z.enum(["yes", "no", "unstated"]);
export const PayType = z.enum(["annual_base", "ote", "hourly"]);
export const PaySource = z.enum(["ats", "text", "none"]);

export const SalaryRange = z.object({
  location: z.string(),
  min: z.number().int().nonnegative(),
  max: z.number().int().nonnegative(),
  currency: z.string().length(3),
  payType: PayType,
});

const PostingId = z.number().int().positive();

// One card in the match feed.
export const FeedItem = z.object({
  postingId: PostingId,
  rank: z.number().int().positive(),
  company: z.string(),
  title: z.string(),
  url: z.url(), // the original posting; we link out instead of republishing it
  tracks: z.array(Track),
  seniority: Seniority,
  remotePolicy: RemotePolicy,
  locations: z.array(z.string()),
  salaryRanges: z.array(SalaryRange),
  whyMatches: z.string().nullable(), // null until the re-ranker has written a note
  promptVersion: z.string(),
});

export const Feed = z.object({
  profile: z.string(),
  generatedAt: z.iso.datetime({ offset: true }),
  items: z.array(FeedItem),
});

export const PostingFacts = z.object({
  tracks: z.array(Track),
  seniority: Seniority,
  yearsMin: z.number().int().nonnegative().nullable(),
  salaryRanges: z.array(SalaryRange),
  paySource: PaySource,
  locations: z.array(z.string()),
  remotePolicy: RemotePolicy,
  visaSponsorship: Visa,
  requiredSkills: z.array(z.string()),
  preferredSkills: z.array(z.string()),
});

export const PostingDetail = z.object({
  id: PostingId,
  company: z.string(),
  title: z.string(),
  url: z.url(),
  status: z.enum(["open", "closed"]),
  facts: PostingFacts.nullable(), // null until the posting has been extracted
  promptVersion: z.string().nullable(),
});

export const Profile = z.object({
  name: z.string(),
  tracks: z.array(Track),
  locations: z.array(z.string()),
  minPay: z.number().int().nonnegative().nullable(),
  skills: z.array(z.string()),
});

export const MarketSkills = z.object({
  asOf: z.iso.datetime({ offset: true }),
  totalPostings: z.number().int().nonnegative(),
  // A list, not a {code: count} map: data-valued keys would be mangled by camelizeKeys.
  skills: z.array(z.object({ code: z.string(), count: z.number().int().nonnegative() })),
});

export const FeedbackKind = z.enum(["good_match", "not_relevant", "applied", "wrong_field"]);

export const FeedbackRequest = z.object({
  profile: z.string().min(1),
  postingId: PostingId,
  kind: FeedbackKind,
  field: z.string().optional(), // which field was wrong, for kind = "wrong_field"
});

export type Track = z.infer<typeof Track>;
export type SalaryRange = z.infer<typeof SalaryRange>;
export type FeedItem = z.infer<typeof FeedItem>;
export type Feed = z.infer<typeof Feed>;
export type PostingFacts = z.infer<typeof PostingFacts>;
export type PostingDetail = z.infer<typeof PostingDetail>;
export type Profile = z.infer<typeof Profile>;
export type MarketSkills = z.infer<typeof MarketSkills>;
export type FeedbackRequest = z.infer<typeof FeedbackRequest>;
