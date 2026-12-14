# API

The HTTP API the web app reads (M4). FastAPI, in `pipeline/src/jobradar/api/`. Run it locally with `make api` (http://127.0.0.1:8000, interactive docs at `/docs`, schema at `/openapi.json`). The Pydantic models in `api/schemas.py` and `feedback.py` are the source of truth; this page explains them for the web side.

JSON keys are snake_case everywhere. Timestamps are ISO 8601 with a UTC offset.

## Auth

Every route except `/healthz` needs a signed-in profile, resolved by one dependency (`api/deps.py: current_profile`). Routes never take a profile id or name: the caller is always "me".

| Mode | How it's set | What a request must send |
|---|---|---|
| `none` (default) | nothing set | nothing works: every user route is `401` (fails closed) |
| `session` | `JOBRADAR_AUTH_MODE=session` | `Authorization: Bearer <session_token>` from `POST /auth/verify` |
| `dev_header` (local only) | `JOBRADAR_AUTH_MODE=dev_header` **and** `JOBRADAR_ENV=dev` or `test` (`make api` sets both) | `X-Dev-Profile: <profile name>` (a profile made with `make profile ARGS="create ..."`) |

`JOBRADAR_ENV` defaults to `production`, and the app refuses to start with `dev_header` in production. In production `/docs` and `/openapi.json` are off.

Session mode settings:
- `JOBRADAR_WEB_URL` (default `http://localhost:3000`) is the base of the emailed link, `{web_url}/auth/verify?token=…`.
- `JOBRADAR_EMAIL_BACKEND` is `console` (default; prints the link to stderr only when `JOBRADAR_ENV=dev`) or `resend` (needs `RESEND_API_KEY` and `JOBRADAR_EMAIL_FROM`).
- In production the app refuses to start in session mode unless the backend is `resend` and the web URL is `https://` (D-055).

CORS: `JOBRADAR_CORS_ORIGINS` (comma-separated). `make api` allows `http://localhost:3000`. Calling the API from Next.js server code needs no CORS.

## Errors

Request-validation `422`s never echo the submitted value: the `input` field FastAPI normally includes is removed, because it would carry a resume or an email address back.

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

### `POST /auth/magic-link`

Body `{email: string}`. Session mode only (`404` otherwise). Always `202 {status: "sent", message}`, whether or not the address has a profile, so it never reveals accounts. `422` for a malformed email, `429` after 5 links to one address in 15 minutes, `503` if the email provider refused. Links last 15 minutes and work once.

### `POST /auth/verify`

Body `{token: string}`. `200 {session_token, expires_at}`, or `401` for an unknown, expired or used link. The first sign-in for an address creates an empty profile with a generated handle (`user-<hex>`, D-055). Sessions last 30 days and are not extended by use. Web: send the token from the page (a button or client request), never on a server-side GET, or mail scanners that open links will use it up; keep the session token in an httpOnly cookie.

### `POST /auth/sign-out`

`Authorization: Bearer <session_token>`. `204` even if the session was already gone; `401` only without a Bearer header.

### `POST /me/postings/{posting_id}/learn`

"What would I need to learn for this role?" for the signed-in profile, as a plain-text markdown stream. No request body.

- `200` `text/plain; charset=utf-8` with `X-Learn-Cache: hit|miss` and `Cache-Control: private, no-store`.
  - `hit`: the saved note, sent at once.
  - `miss`: written now and streamed as it's generated. It's saved only if the stream finishes and the note passes validation: non-blank, cites at least one paragraph, and cites only the posting's evidence paragraphs.
- The note cites paragraphs as `[¶N]`, the ids in `GET /postings/{id}`'s evidence paragraphs (0 is the job-board header).
- Cache key: the profile, the posting text (`content_hash`), the profile's and the posting's facts, and the prompt version. Editing your skills, a re-extraction or a new prompt version means a new note.
- Errors before any text is sent:
  - `401` not signed in
  - `404` the posting doesn't exist or has no current extracted facts
  - `409` the profile has no skills yet
  - `502` the model call failed before any text; nothing was saved
  - `503` no LLM API key on this server
- If the stream breaks after text was sent, the body ends without its terminating chunk. Clients must treat that as an error, and nothing was saved.
- Cost: a miss is a paid call (`llm_runs.purpose = 'learn'`, sensitive, so no text is stored there). A hit is free.
- The web app calls this through its own `POST /api/learn/{postingId}`, which adds the caller's identity server-side.

### `GET /digest/unsubscribe?p=&t=` · `POST /digest/unsubscribe?p=&t=`

No sign-in: the link from the digest email is the credential (`p` = profile id, `t` = HMAC-SHA256 of it under `JOBRADAR_DIGEST_SECRET`, D-058). Both answer **HTML**, not JSON, with `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.

- `GET` shows a confirmation page with an "Unsubscribe" button. It never changes anything, because mail scanners open links.
- `POST` sets `profiles.digest_enabled = false` and returns an "unsubscribed" page. Both the button and mail clients' one-click unsubscribe use it (RFC 8058, body `List-Unsubscribe=One-Click`; the body is ignored and `p`/`t` come from the query). It's idempotent, and a valid link for a deleted profile also gets 200.
- `400` for a missing, malformed or wrong `p`/`t`: one fixed page that says nothing about the profile.
- `503` when the server has no `JOBRADAR_DIGEST_SECRET`.

### `GET /digest/feedback?p=&j=&r=&k=&t=` · `POST /digest/feedback?p=&j=&r=&k=&t=&e=`

The "Good match" / "Not relevant" links under each posting in the digest. No sign-in: `t` is an HMAC-SHA256 under `JOBRADAR_DIGEST_SECRET` over profile `p`, posting `j`, match run `r` and kind `k`, in a context separate from unsubscribe tokens. `k` is `good_match` or `not_relevant` only. HTML, `no-store`, `no-referrer`, like unsubscribe.

- `GET` shows a confirmation button and records nothing (mail scanners). Its form posts back with `e`, a fresh event id for that page view.
- `POST` records the vote with `record_feedback` (`source: "email"`, `match_run_id: r`, `client_event_id: e`), the same table and rules as `POST /feedback`. Resubmitting one page is deduplicated by `e`; a new click is a new vote, and the latest wins.
- `400` for a bad or missing `p`/`j`/`r`/`k`/`t`, a `POST` without a UUID `e`, or `e` reused for a different vote.
- `404` when the match no longer exists for that profile (re-matched away, or profile deleted); nothing is recorded.
- `503` without the secret.

### `GET /healthz`

`200 {"status": "ok"}` when the API can reach Postgres. No auth.

### `GET /me/profile`

```ts
{
  id: number; name: string
  facts: { skills: string[]; tracks: Track[]; seniority: Seniority; years_experience: number | null }
  filters: { tracks: Track[]; seniorities: Seniority[]; locations: string[]; remote_ok: boolean; min_pay_usd: number | null }
  has_resume: boolean          // the resume text itself is never returned
  digest_enabled: boolean      // weekly digest opt-in (D-058)
  created_at: string; updated_at: string
}
```

### `PATCH /me/profile`

Body: `{ facts?: ProfileFacts; filters?: MatchFilters; digest_enabled?: boolean }`, at least one. `digest_enabled` turns the weekly digest back on after an unsubscribe, or off (D-058). Facts and filters, when given, are **replaced whole** (send the full edited object, not a diff). Returns the updated profile. `422` on an unknown skill code (rejected, not silently dropped) or an empty body.

### `POST /me/profile/resume`

Paste a resume; the model drafts new facts from it.

```ts
// request
{ resume_text: string }       // not blank after trimming, at most 50,000 characters
```

Returns the updated profile, the same body as `GET /me/profile` (`has_resume` is now `true`).

- The new facts **replace the stored facts whole**, including the user's own edits: show the draft and let them edit again with `PATCH /me/profile`. Filters are not touched.
- This is a paid LLM call and takes a few seconds; disable the button while it runs and don't retry automatically.
- `422`: `resume_text` missing, blank or too long (request-validation shape; no model call is made). `502 {"detail": "resume extraction failed, try again"}`: the model refused, was cut off or returned nothing usable; the profile is unchanged. `503`: the server has no LLM API key configured.
- The resume text is stored (so it can be re-extracted later) but never returned, logged or traced.

Creating the profile itself comes with sign-in; until then make one with `make profile`.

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

### `GET /market/skills`

Which taxonomy skills open postings ask for, counted on request (no caching).

```ts
{
  total_postings: number      // open postings with successfully extracted facts
  skills: Array<{
    code: string              // taxonomy code (docs/SKILLS.md)
    name: string              // its description there, e.g. "Python"
    required: number          // postings listing it as required
    preferred: number         // postings listing it as preferred
  }>
}
```

- Counts are **postings**, not mentions: a posting citing `PY` twice counts once. A posting listing a skill as both required and preferred counts in both columns, so `required + preferred` can exceed `total_postings`.
- Sorted by `required + preferred` descending, then `code`. Skills with no postings are left out; `skills` is `[]` when there are no postings.
- Closed postings and postings whose extraction failed are not counted. Facts extracted from an older version of a still-open posting are counted.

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
