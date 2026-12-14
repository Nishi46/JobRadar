// The API contract as the web app sees it: docs/API.md, field by field. The Pydantic
// models in pipeline/src/jobradar/api/schemas.py are the source of truth; this file is
// the only one in web/ that describes API payloads.
//
// Schemas describe responses *after* client.ts has camelized the keys (D-041), so field
// names are camelCase here and snake_case on the wire (`displaySalary` <- `display_salary`).
// Enum values and skill codes are not converted and match the Python Literals in
// pipeline/src/jobradar/facts.py and taxonomy.py.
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
export const PostingStatus = z.enum(["open", "closed"]);
// The relevance kinds a user can currently be in for a posting (latest wins).
export const MyFeedback = z.enum(["good_match", "not_relevant", "applied"]);

const Id = z.number().int().nonnegative();
const Count = z.number().int().nonnegative();
const Timestamp = z.iso.datetime({ offset: true });
const ParagraphIds = z.array(Id);

export const PromptRef = z.object({
  promptName: z.string(),
  promptVersion: z.number().int(),
  model: z.string().nullable(),
});

export const SalaryRange = z.object({
  location: z.string(), // "" when the range has no location
  min: z.number().int().nonnegative(),
  max: z.number().int().nonnegative(),
  currency: z.string().length(3),
  payType: PayType,
});

// --- profile -------------------------------------------------------------------------

export const ProfileFacts = z.object({
  skills: z.array(z.string()),
  tracks: z.array(Track),
  seniority: Seniority,
  yearsExperience: z.number().int().nonnegative().nullable(),
});

export const MatchFilters = z.object({
  tracks: z.array(Track),
  seniorities: z.array(Seniority),
  locations: z.array(z.string()),
  remoteOk: z.boolean(),
  minPayUsd: z.number().int().nonnegative().nullable(),
});

export const Profile = z.object({
  id: Id,
  name: z.string(),
  facts: ProfileFacts,
  filters: MatchFilters,
  hasResume: z.boolean(), // the resume text itself is never returned
  digestEnabled: z.boolean(), // opted in to the new-matches email (D-058)
  createdAt: Timestamp,
  updatedAt: Timestamp,
});

// --- feed ----------------------------------------------------------------------------

export const MatchRun = z.object({
  id: Id,
  createdAt: Timestamp,
  status: z.enum(["ok", "rerank_failed"]), // rerank_failed: stage-1 order, no why-notes
  candidates: Count,
  passedFilters: Count,
  reranked: Count,
  rerank: PromptRef.nullable(),
});

export const FeedItem = z.object({
  rank: z.number().int().positive(),
  postingId: Id,
  company: z.string(),
  title: z.string(),
  url: z.url(), // the original posting; we link out instead of republishing it
  postingStatus: PostingStatus,
  // All four are null when extraction failed for the posting.
  track: z.array(Track).nullable(),
  seniority: Seniority.nullable(),
  remotePolicy: RemotePolicy.nullable(),
  locations: z.array(z.string()).nullable(),
  displaySalary: z.array(SalaryRange),
  paySource: PaySource.nullable(),
  why: z.string().nullable(),
  whyEvidence: ParagraphIds,
  skillsToLearn: z.array(z.string()),
  extraction: PromptRef.nullable(),
  factsFresh: z.boolean(), // false: posting edited since extraction
  myFeedback: MyFeedback.nullable(),
});

export const Feed = z.object({
  matchRun: MatchRun.nullable(), // null: matching has never run for this profile
  items: z.array(FeedItem),
});

// --- posting -------------------------------------------------------------------------

const cited = <T extends z.ZodType>(value: T) => z.object({ value, evidence: ParagraphIds });

export const SkillCite = z.object({ code: z.string(), evidence: Id });

export const PostingFacts = z.object({
  track: cited(z.array(Track)),
  seniority: cited(Seniority),
  yearsMin: cited(z.number().int().nonnegative().nullable()),
  // ONE citation covers every range (D-003); null with no ranges = "not stated".
  salary: z.object({ ranges: z.array(SalaryRange), evidence: Id.nullable() }),
  locations: cited(z.array(z.string())),
  remotePolicy: cited(RemotePolicy),
  visaSponsorship: cited(Visa),
  requiredSkills: z.array(SkillCite),
  preferredSkills: z.array(SkillCite),
});

export const Paragraph = z.object({
  id: Id, // 0 is the derived header (company, title, ATS locations; D-016)
  text: z.string(),
});

export const MatchContext = z.object({
  matchRunId: Id,
  rank: z.number().int().positive(),
  why: z.string().nullable(),
  whyEvidence: ParagraphIds,
  skillsToLearn: z.array(z.string()),
});

export const PostingDetail = z.object({
  id: Id,
  company: z.string(),
  title: z.string(),
  url: z.url(),
  status: PostingStatus,
  firstSeen: Timestamp,
  closedAt: Timestamp.nullable(),
  facts: PostingFacts.nullable(),
  factsFresh: z.boolean(),
  displaySalary: z.array(SalaryRange),
  paySource: PaySource.nullable(),
  extraction: PromptRef.nullable(),
  // Only the cited paragraphs, sorted by id; [] when facts are missing or stale.
  evidenceParagraphs: z.array(Paragraph),
  match: MatchContext.nullable(),
  myFeedback: MyFeedback.nullable(),
});

// --- market --------------------------------------------------------------------------

export const MarketSkill = z.object({
  code: z.string(),
  name: z.string(),
  required: Count,
  preferred: Count,
});

export const MarketSkills = z.object({
  totalPostings: Count,
  // A list, not a {code: count} map: data-valued keys would be mangled by camelizeKeys.
  skills: z.array(MarketSkill),
});

// --- auth ----------------------------------------------------------------------------

export const MagicLinkAccepted = z.object({ status: z.literal("sent"), message: z.string() });

export const Session = z.object({
  sessionToken: z.string().min(1),
  expiresAt: Timestamp,
});

// --- feedback ------------------------------------------------------------------------

export const FeedbackKind = z.enum(["good_match", "not_relevant", "applied", "wrong_field"]);
export const FeedbackSource = z.enum(["card", "email", "posting_page"]);
// LabelField names (D-037): what a wrong_field report points at.
export const FactField = z.enum([
  "track",
  "seniority",
  "years_min",
  "salary",
  "locations",
  "remote_policy",
  "visa_sponsorship",
  "required_skills",
  "preferred_skills",
]);

// The response to POST /feedback (201 new, 200 replay). Provenance is filled in by the
// server; the web only checks the row came back for the event it sent.
export const FeedbackRecord = z.object({
  id: Id,
  clientEventId: z.uuid(),
  postingId: Id,
  matchRunId: Id.nullable(),
  kind: FeedbackKind,
  source: FeedbackSource,
  field: FactField.nullable(),
  hasCorrection: z.boolean(),
  extraction: PromptRef.nullable(),
  rerank: PromptRef.nullable(),
  createdAt: Timestamp,
});

export type Track = z.infer<typeof Track>;
export type Seniority = z.infer<typeof Seniority>;
export type RemotePolicy = z.infer<typeof RemotePolicy>;
export type Visa = z.infer<typeof Visa>;
export type PaySource = z.infer<typeof PaySource>;
export type SalaryRange = z.infer<typeof SalaryRange>;
export type ProfileFacts = z.infer<typeof ProfileFacts>;
export type MatchFilters = z.infer<typeof MatchFilters>;
export type Profile = z.infer<typeof Profile>;
export type MatchRun = z.infer<typeof MatchRun>;
export type FeedItem = z.infer<typeof FeedItem>;
export type Feed = z.infer<typeof Feed>;
export type PostingFacts = z.infer<typeof PostingFacts>;
export type Paragraph = z.infer<typeof Paragraph>;
export type PostingDetail = z.infer<typeof PostingDetail>;
export type MarketSkill = z.infer<typeof MarketSkill>;
export type MarketSkills = z.infer<typeof MarketSkills>;
export type MagicLinkAccepted = z.infer<typeof MagicLinkAccepted>;
export type Session = z.infer<typeof Session>;
export type MyFeedback = z.infer<typeof MyFeedback>;
export type FeedbackKind = z.infer<typeof FeedbackKind>;
export type FactField = z.infer<typeof FactField>;
export type FeedbackRecord = z.infer<typeof FeedbackRecord>;
