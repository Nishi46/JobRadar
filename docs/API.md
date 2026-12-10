# API

The HTTP API the web app reads (M4). FastAPI, in `pipeline/src/jobradar/api/`. Run it locally with `make api` (http://127.0.0.1:8000, interactive docs at `/docs`, schema at `/openapi.json`). The Pydantic models in `api/schemas.py` and `feedback.py` are the source of truth; this page explains them for the web side.

JSON keys are snake_case everywhere. Timestamps are ISO 8601 with a UTC offset.

## Auth

Every route except `/healthz` needs a signed-in profile, resolved by one dependency (`api/deps.py: current_profile`). Routes never take a profile id or name: the caller is always "me".

| Mode | How it's set | What a request must send |
|---|---|---|
| `none` (default) | nothing set | nothing works: every user route is `401` until magic-link sign-in exists |
| `dev_header` (local only) | `JOBRADAR_AUTH_MODE=dev_header` **and** `JOBRADAR_ENV=dev` or `test` (`make api` sets both) | `X-Dev-Profile: <profile name>` (a profile made with `make profile ARGS="create ..."`) |

`JOBRADAR_ENV` defaults to `production`, and the app refuses to start with `dev_header` in production. In production `/docs` and `/openapi.json` are off.

CORS: `JOBRADAR_CORS_ORIGINS` (comma-separated). `make api` allows `http://localhost:3000`. Calling the API from Next.js server code needs no CORS.

## Errors

FastAPI's shape: `{"detail": "..."}` for `401`, `404`, `409` and our own `422`s; request-validation `422`s have `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}`.

A `404` never says whether something exists for *another* profile: someone else's match run answers exactly like a missing one.

## Shared shapes

```ts
type PromptRef = { prompt_name: string; prompt_version: number; model: string | null }

type SalaryRange = {
  location: string            // "" when the range has no location
  min: number; max: number
  currency: string            // ISO 4217
  pay_type: "annual_base" | "ote" | "hourly"
}

type FeedbackKind = "good_match" | "not_relevant" | "applied" | "wrong_field"
type FactField = "track" | "seniority" | "years_min" | "salary" | "locations"
  | "remote_policy" | "visa_sponsorship" | "required_skills" | "preferred_skills"
```

`ProfileFacts`, `MatchFilters` and `PostingFacts` are the pipeline's models (`profiles.py`, `facts.py`); `/docs` shows them in full.

## Routes

### `GET /healthz`

`200 {"status": "ok"}` when the API can reach Postgres. No auth.

### `GET /me/profile`

```ts
{
  id: number; name: string
  facts: { skills: string[]; tracks: Track[]; seniority: Seniority; years_experience: number | null }
  filters: { tracks: Track[]; seniorities: Seniority[]; locations: string[]; remote_ok: boolean; min_pay_usd: number | null }
  has_resume: boolean          // the resume text itself is never returned
  created_at: string; updated_at: string
}
```

### `PATCH /me/profile`

Body: `{ facts?: ProfileFacts; filters?: MatchFilters }`, at least one. Each one given is **replaced whole** (send the full edited object, not a diff). Returns the updated profile. `422` on an unknown skill code (rejected, not silently dropped) or an empty body.

Creating a profile from a resume is not in the API yet (it needs sign-up; use `make profile`).

### `GET /me/feed?match_run_id=`

The latest match run for me, or the given one (`404` if it isn't mine).

```ts
{
  match_run: null | {         // null: matching has never run for this profile
    id: number; created_at: string
    status: "ok" | "rerank_failed"   // rerank_failed: stage-1 order, no why-notes
    candidates: number; passed_filters: number; reranked: number
    rerank: PromptRef | null
  }
  items: Array<{
    rank: number; posting_id: number
    company: string; title: string
    url: string                    // the original posting: link out, don't republish
    posting_status: "open" | "closed"
    track: string[] | null; seniority: string | null; remote_policy: string | null
    locations: string[] | null     // all null when extraction failed for the posting
    display_salary: SalaryRange[]; pay_source: "ats" | "text" | "none" | null
    why: string | null; why_evidence: number[]; skills_to_learn: string[]
    extraction: PromptRef | null
    facts_fresh: boolean           // false: posting edited since extraction
    my_feedback: "good_match" | "not_relevant" | "applied" | null  // latest wins
  }>
}
```

No description text, by design (CLAUDE.md): the card shows extracted fields and links to `url`.

### `GET /postings/{posting_id}?match_run_id=`

```ts
{
  id: number; company: string; title: string; url: string
  status: "open" | "closed"; first_seen: string; closed_at: string | null
  facts: PostingFacts | null       // every field with its evidence paragraph ids
  facts_fresh: boolean
  display_salary: SalaryRange[]; pay_source: string | null
  extraction: PromptRef | null
  evidence_paragraphs: Array<{ id: number; text: string }>
  match: null | { match_run_id: number; rank: number; why: string | null;
                  why_evidence: number[]; skills_to_learn: string[] }
  my_feedback: "good_match" | "not_relevant" | "applied" | null
}
```

- `evidence_paragraphs` holds **only the paragraphs the facts cite** (plus the why-note's, with `match_run_id`), sorted by id. To highlight a field, look up its `evidence` ids here. Everything else of the description stays with the employer; the page links to `url` for the full text.
- Paragraph `0` is the derived header (company, title, ATS locations and fields; D-016), returned when cited.
- With stale facts (`facts_fresh: false`) or no facts, `evidence_paragraphs` is `[]`: old citations point at text that has since changed.
- Salary cites one paragraph for all its ranges (`facts.salary.evidence`). The shown pay is `display_salary`, which may come from the ATS (`pay_source: "ats"`) rather than the text.
- `match_run_id` must be one of my runs and contain the posting, else `404`.

### `POST /feedback`

```ts
// request
{
  client_event_id: string        // UUID, made once per click; see idempotency
  posting_id: number
  match_run_id?: number | null   // required when source is "card"
  kind: FeedbackKind
  source: "card" | "email" | "posting_page"
  field?: FactField              // required for wrong_field, forbidden otherwise
  corrected_value?: unknown      // wrong_field only; see below
}

// response (201 new, 200 replay)
{
  id: number; client_event_id: string; posting_id: number; match_run_id: number | null
  kind: FeedbackKind; source: string; field: FactField | null
  shown_value: unknown           // wrong_field: the value the card showed
  has_correction: boolean; corrected_value: unknown
  extraction: PromptRef | null   // what produced the fields the user saw
  rerank: PromptRef | null       // what produced the rank and why-note
  created_at: string
}
```

- **Idempotency.** Generate `client_event_id` once per user action (`crypto.randomUUID()`) and reuse it on retries. The same id with the same body returns the first row with `200`; with a different body, `409`. For email links, derive it deterministically (a UUIDv5 of digest id + posting + kind) so a second click is a replay.
- **Changing your mind.** Feedback is an append-only log: posting `not_relevant` after `good_match` adds a row, and `my_feedback` shows the latest. There is no delete yet.
- **`corrected_value`.** Leave it out to say "this is wrong, I don't know the right value". Send `null` to say "the right value is null" (e.g. `years_min` not stated). Otherwise it must have the field's value shape: `track` a non-empty list of tracks, `seniority` / `remote_policy` / `visa_sponsorship` one allowed value, `years_min` a non-negative int, `locations` a list of strings, `salary` a list of `SalaryRange`, `required_skills` / `preferred_skills` a list of taxonomy codes.
- **Provenance is the server's job.** The client never sends prompt versions; extra keys are `422`.
- `404`: the posting doesn't exist, or (`match_run_id`, `posting_id`) isn't an item of one of my runs. `422`: validation, or `wrong_field` on a posting with no extracted fields.
