# Decision Log

Every non-obvious technical choice: a library, a schema shape, a metric, a threshold, a model. Newest first. In Teach-mode areas, write the "Why" yourself.

**Format**

```
## D-### · YYYY-MM-DD · <decision in a few words>

**Context:** what problem forced a choice
**Options considered:** A, B, C (one line each on the tradeoff)
**Decision:** what we picked
**Why:** the reasoning, in 2–4 sentences
**Revisit if:** the signal that would make us change our minds
```

---

## D-062 · 2026-12-16 · Deploy web and API as one Vercel project (Services); workers stay on the laptop

**Context:** I want to host the app for free. Vercel detects both `web/` and `pipeline/`. Built by Claude at my request (Delegate).
**Options considered:** Two Vercel projects (the API gets its own public URL); one project with Services (beta: one domain, the API can be internal); Railway or Fly.io for the API and workers, as in PLAN.
**Decision:** One project, `vercel.json`. `web` is public. `pipeline` is internal except `/digest/*`, which email links open without signing in. `web` reaches it through a binding that sets `JOBRADAR_API_URL`. `pipeline/main.py` is the entrypoint. The build copies `prompts/` into `pipeline/`, because only that folder ships. Postgres goes on Supabase (my choice over Neon; both are free): Vercel uses the transaction pooler, so `db.connect` turns prepared statements off, and the Data API stays disabled because the tables have no row-level security. Polling, extraction, matching and the digest keep running on the laptop against Supabase.
**Why:** The browser never calls the API directly (D-040), so most of it needs no public URL. Workers don't fit Vercel's free plan (each cron runs once a day, functions stop at 300 s).
**Costs of this choice:** Services is in beta; postings go stale while the laptop is off; a new user's feed is empty until matching runs; Supabase's free plan allows 500 MB (about 164 MB used without `raw_fetches`) and pauses a project after a week of low activity.
**Revisit if:** the database nears 500 MB, the laptop's uptime hurts freshness, or Services changes or stops being free.

---

## D-061 · 2026-12-15 · Free open-weight models on OpenRouter for every live LLM call

**Context:** I don't want to pay for tokens. Spend to date was about $5 (Haiku extraction, GPT re-rank and learn notes, Sonnet judge).
**Options considered:**
- Local models with Ollama: free and private, but I want a hosted API.
- Groq free tier: its 8K tokens a minute is less than one extraction call (about 9.5K).
- Cerebras: a $5 trial that expires after 30 days.
- LiteLLM: a connector, not a host, and its fallback and budgets are what I plan to build in M5.
- OpenRouter with $10 of credit: 1,000 free calls a day instead of 50.
**Decision:** OpenRouter with no credit. `nvidia/nemotron-3.5-super-vl:free` for `extract_posting` v6 (public postings only: NVIDIA is not a zero-retention host). `z-ai/glm-5.3:free` for the calls that carry profile data: `extract_profile` v2, `rerank` v2, `learn_gaps` v4 and `judge_why` v3. Prompt text is unchanged. Code refuses any model id without `:free`, and every call marked `sensitive` requires zero retention and no training. Extraction stops at 40 calls a day and at the first API error. `extract_posting` v6 goes live only if it passes the gate against v4.
**Why:** _to be written by me._
**Costs of this choice:** an eval takes about 4 days, GLM's only free host has been unreliable (about 42% uptime, and every call rejected as overloaded, on the day of the decision), NVIDIA's free endpoints are for development and testing only, free models can be withdrawn, and the judge is now the same model that writes the notes. `plant_unfaithful` stays on GPT because planted notes must come from a different family than the judge.
**Revisit if:** v6 fails the gate, the free model disappears, or the daily limit blocks real use.

---

## D-060 · 2026-12-14 · "What would I need to learn": a plain-text stream, cached per profile and posting, validated before it's cached; AI SDK on the web

**Context:** PLAN M4 asks for a streamed answer, cached after the first generation. CLAUDE.md says every LLM output is validated before it is stored or shown, but streaming shows text as it arrives. Built by a Claude agent at my request (Delegate). Code: `learn.py`, `api/learn_routes.py`, `prompts/learn_gaps.v1.md`, `stream_text` on both providers, migration 0009, `web/src/app/api/learn/`, `components/learn-panel.tsx`.
**Options considered:**
- Stream format: plain text chunks, or the AI SDK's data protocol (SSE with typed parts).
- Cache key: the profile's facts only, or the profile's and the posting's facts.
- Validation: wait for the whole answer and validate it before showing, or stream it and validate before caching.
- Web rendering: `react-markdown` (a large dependency tree), or a small renderer for the subset of markdown the prompt allows.
**Decision:**
- *Stream:* plain `text/plain`, with `X-Learn-Cache: hit|miss`. A failure before any text is a 502; after text has been sent, the body is cut off.
- *Cache key:* `facts_hash` is a sha256 over both fact sets, alongside `content_hash` and the prompt name and version. A re-extraction can change the posting's facts while its text stays the same.
- *Validation:* stream first; validate the finished note (non-blank, cites at least one paragraph, cites only paragraphs it was shown) before caching it. A failed note isn't cached, its run is `invalid`, and the stream is cut off so the client shows an error.
- *Model input:* the profile's skills, tracks, seniority and years (never the resume or filters), plus the posting's facts and only the paragraphs those facts cite, so every citation links to evidence on the page.
- *Model:* `claude-haiku-5-5`, effort low, about $0.0005 a note. The call is sensitive (D-020).
- *Refusals:* 409 for a profile with no skills (avoids paying for "you need everything"); 404 when the posting's facts are stale.
- *Web:* `ai@7.1.5` and `@ai-sdk/react@4.0.201`, `useCompletion` in text mode with a custom `fetch`, so it can read the status and cache header. A route-handler proxy adds `authHeaders()` server-side (D-040) and refuses a cross-site `Origin`. A small markdown renderer only builds React elements and never follows links.
**Why:**
- Plain text keeps the API simple.
- Caching only a validated note means a bad note is never served twice.
- A small renderer means fewer dependencies (less supply-chain risk).
**Gaps:**
- The streamed text is shown before it's validated; only the cached copy is validated.
- Streamed calls have no Langfuse span, though they're still in `llm_runs`.
- If the client disconnects in a narrow window, no `llm_runs` row is written.
- No full browser run (Server Actions for sign-in and verify are covered only by unit tests).
- The Anthropic stream is untried end to end (no credits on 2026-12-14; the failure path behaved as designed: 502, two `api_error` rows at $0, nothing cached). The OpenAI stream worked through the web proxy: a miss streamed with the first byte at 1.6 s, then a hit returned the identical note in 24 ms.
**Fixed 2026-12-14 (e2e run):** the Origin check compared against `request.url`, which is the server's own view (`next start` calls itself localhost; behind a proxy it's an internal address), so it refused real same-origin calls. It now compares the Origin's host with the host the browser addressed: the first `X-Forwarded-Host`, else `Host`, ignoring the scheme because a proxy terminates TLS. Covered by a route test with a local case and a proxied case.
**Changed 2026-12-14 (`learn_gaps.v2`):** moved to OpenAI `gpt-6.2-sol` (effort low, `max_tokens` 4000 because OpenAI counts reasoning tokens against the cap) because the Anthropic account had no credits, and the Claude subscription can't pay for API calls. The prompt text is unchanged. It's the only OpenAI model already priced and proven here. The first real note cost $0.0058 (1,595 input and 262 output tokens, 6.0 s), about 12x Haiku's estimate; a cache hit costs nothing. v1 notes stay cached under v1 and aren't served for v2. Revisit: go back to Haiku once there are credits, if the OpenAI notes aren't clearly better.
**Changed 2026-12-14 (`learn_gaps.v3`):** the prompt now skips the soft skills COMMS, OWN and PRODUCT. The first v2 note listed communication, ownership and product sense as "gaps" only because the profile didn't list them, which reads as preachy and pushed out technical advice. The rule names taxonomy codes rather than saying "soft skills", so the model doesn't have to judge what counts. LEAD stays, because senior postings test for it. Alternative: drop those codes from the posting input in code (deterministic, fewer tokens). Not chosen yet, because the posting's paragraphs mentioning them would still be shown; revisit if the model ignores the rule. Spot check on 2026-12-14: 5 non-golden postings that each required 2 or 3 of those skills, 0 of 5 leaked, all passed validation, $0.021 in total. A non-engineering role (Recruiting Coordinator, OWN and COMMS only) correctly got "no technical skill gaps". With 5 notes this rules out a common leak, not a rare one.
**Revisit if:** notes often fail validation (then validate while streaming, or buffer first), more prompts start streaming (add stream tracing), or `learn_notes` grows (retention job).

## D-059 · 2026-12-14 · Web sign-in: httpOnly `jr_session` cookie, link used only on a button POST; card feedback as optimistic toggles

**Context:** The web side of D-055, plus feedback buttons on feed cards (D-037). Built by a Claude agent at my request (Delegate).
**Options considered:**
- Where the session token lives: localStorage (readable by any script) or an httpOnly cookie.
- How the link is used up: on the GET (mail scanners burn it) or on a button press.
- Stripping the token from the URL: a proxy redirect (puts it in a second cookie) or `history.replaceState`.
- Cookie name: the `__Host-` prefix (can't work on http://localhost) or a plain name.
**Decision:**
- *Session cookie:* `jr_session` is httpOnly, SameSite=Lax and Path=/, and expires at the API's `expires_at`. It's Secure everywhere except plain-http localhost. It's set only in `verifyAction`; sign-out always clears it, even if the API call fails.
- *Verify page:* `/auth/verify` renders a "Sign in" button, and a Server Action posts the token. `replaceState` strips the token from the URL on mount. `src/proxy.ts` (Next 16's name for middleware) adds `Referrer-Policy: no-referrer` and `no-store` to that route only.
- *Identity:* `authHeaders()` sends `Bearer` from the cookie, or falls back to `X-Dev-Profile` for local dev.
- *Feedback:* Good match, Not relevant and Applied are `aria-pressed` toggles. Each click gets one `client_event_id`, which "Try again" reuses, so a retry can't double-vote. Pressing the current choice sends nothing (the log has no delete).
- *Wrong field:* offered only for fields a card shows, with an optional correction in that field's value shape. There's no free-text reason, because the API has none and rejects extra keys.
**Why:** The token never reaches page scripts and can't leak through a Referer header. A scanner's GET can't use a link up. Identity still has one seam.
**Not verified:** a real magic-link round trip in a browser, Safari and the localhost cookie, and real `POST /feedback` responses.
**Revisit if:**
- Web and API share an origin, or local dev moves to https (then use the `__Host-` prefix).
- Users want to explain a wrong field in their own words (needs an API field) or want undo (a retraction kind).

## D-058 · 2026-12-14 · Weekly digest: send then record, HMAC unsubscribe links, no paid re-rank by default

**Context:** M4 emails new matches weekly. Built by a Claude agent at my request (Delegate). Code: `digest.py`, `email.py`, `api/digest_routes.py`, migration 0010 (written by Claude, the lead session).
**Options considered:**
- When to record: before sending (a crash loses matches) or after (a crash after the send duplicates them).
- Unsubscribe: require sign-in (breaks one-click and mail clients), a stored random token per profile, or a stateless HMAC of the profile id.
- Unsubscribe on GET (mail scanners would unsubscribe people), or GET confirms and POST acts.
- Matching: re-run it in the digest (a paid LLM call per profile per week), or reuse the latest ok run.
**Decision:**
- `digests` and `digest_sends` rows are written only after the provider accepts the email, in one transaction. A failed send is retried next run. Each posting is emailed at most once per profile.
- Unsubscribe links carry `p=<id>&t=HMAC-SHA256(JOBRADAR_DIGEST_SECRET, context||id)`, compared in constant time. GET shows a confirmation; POST (the button, or RFC 8058 one-click) sets `digest_enabled=false`. Every bad link gets the same 400.
- By default the digest uses the latest ok run if it's at most 8 days old, and otherwise skips the profile. `make digest MATCH=1` re-runs matching first.
- Only postings with a why-note, still open and not edited since the run. No description text, only links to our page and the original (CLAUDE.md).
**Why:** A duplicate email beats a silently lost match. HMAC needs no new table and can't be guessed. Scanners open GET links. The digest shouldn't spend money unless asked.
**Gaps:**
- Nothing can turn the digest back on: neither `/me/profile` nor the web app exposes `digest_enabled`.
- If Resend accepts the email but the database write then fails, the next run sends those postings again.
- Resend's `headers` format and its handling of List-Unsubscribe aren't verified, and Resend has never been called for real.
**Revisit if:** links need revoking (rotating the secret kills every link at once), or duplicates show up in practice.

## D-057 · 2026-12-14 · Web: Server Actions re-validated with Zod, evidence via URL fragments, skill names from /market/skills, tokens in globals.css

**Context:** The first real M4 pages (profile, feed, posting, market) in `web/`. Built by a Claude agent at my request (Delegate).
**Decision:**
- *Mutations* are Server Actions with typed payloads, re-checked with Zod on the server (`lib/profile-form.ts`). Server Actions are public POST endpoints, so the server must re-validate. Forms are controlled, so a 502 doesn't wipe the pasted resume. Not chosen: `<form action>` with FormData, or route handlers.
- *Evidence highlighting* uses `#para-N` links and CSS `:target`: no client JavaScript, keyboard-friendly, shareable. Not chosen: hover or click state in a client component.
- *Skill display names* come from `GET /market/skills`, so there's no second copy of the taxonomy and no new route. Cost: a skill with no postings has no name, and the editor marks it "(not seen in postings)". Not chosen: duplicating the taxonomy, or adding `GET /taxonomy/skills`.
- *Design tokens* live in `web/src/app/globals.css` (`@theme`). Every text pair has at least 6.2:1 contrast, and yellow is reserved for evidence.
- *Identity* is set in one function, `authHeaders()` in `lib/api/client.ts`. Today it sends `X-Dev-Profile` from the server-only `JOBRADAR_DEV_PROFILE`; session cookies (D-055) replace it there.
**Revisit if:**
- The site must work without JavaScript (Server Actions).
- Several paragraphs need highlighting at once (`:target`).
- Users are confused by skills with no name (add a taxonomy endpoint).
**Known gaps:** a missing posting renders the not-found page with HTTP 200, because streaming starts before the 404 is known. The forms' Server Actions haven't been exercised against the real backend. Vitest needs Node 22 (`.nvmrc`); the shell's default Node 20 crashes it.

## D-056 · 2026-12-14 · Market skill counts per posting; resume upload failures are 502; 422s never echo input

**Context:** M4 adds `GET /market/skills` and `POST /me/profile/resume` (D-054). Built by a Claude agent at my request (Delegate).
**Options considered:**
- Market counting: distinct postings per list, mentions, or only facts matching the current text (as matching does). Compute per request, or a precomputed table.
- Extraction failure status: 502 (upstream fault, retryable) or 422 (blames the input).
- Validation errors: FastAPI's default 422 (echoes each bad field's `input`) or a handler that drops it.
**Decision:**
- Market counts distinct open postings with `ok` facts, per list (required, preferred), in one SQL statement on each request. A skill in both lists of one posting counts in both columns, and facts from an older text of a still-open posting count.
- Extraction failure returns 502 with a fixed message, and no model output ever reaches the response. The server answers 503 when it has no LLM key.
- An app-wide 422 handler removes `input` and `ctx` from validation errors.
**Why:**
- Postings answer "how many jobs ask for X", and an older extraction is still a fair estimate of demand. At this data size a query per request is cheap.
- A too-long resume or a bad sign-in email would otherwise come back inside the 422.
**Revisit if:** the market query gets slow (precompute weekly, as PLAN says), or the stale-facts share grows (D-051). A per-user limit on the paid resume call is M5.

## D-055 · 2026-12-14 · Magic-link sign-in: hashed single-use links, fixed 30-day sessions, generated handles, no account enumeration

**Context:** D-054 needs sign-in to create profiles. Built by a Claude agent at my request (Delegate). Code: `auth.py`, `email.py`, `api/auth_routes.py`, migration 0008.
**Options considered:**
- Sessions: signed JWTs (can't be revoked without a deny list) or opaque random tokens in a table.
- Token storage: bcrypt or argon2 (pointless when the token has 256 random bits) or sha256.
- Session lifetime: sliding (a stolen token can be kept alive forever) or fixed.
- Profile `name` for sign-ups: the email (personal data in the CLI, `X-Dev-Profile`, responses and logs) or a generated handle.
- Rate-limited magic-link requests: a silent 202 or a 429.
**Decision:**
- Links: `secrets.token_urlsafe(32)`, only the sha256 stored, single use, 15 minutes. At most 5 per address per 15 minutes.
- Sessions: 30 days, fixed, revocable.
- First sign-in creates an empty profile named `user-<12 hex>`, with the email in its own unique column.
- `POST /auth/magic-link` answers the same 202 for known and unknown addresses, and 429 past the limit (the limit doesn't depend on whether a profile exists, so it reveals nothing).
- In production, session mode refuses to start without the Resend backend and an https web URL.
**Why:** A database leak yields no usable tokens. Sign-out really revokes. Expiry is judged on one clock (Postgres `now()`). Production config failures are caught at startup, like D-039.
**Not done (M5):** a per-IP limit (today anyone can make us email many addresses), cleanup of old `auth_tokens` rows (they hold emails), "sign out everywhere". Resend's request shape was checked against its docs but never called.

## D-054 · 2026-12-14 · First sign-in creates the profile; a resume upload saves its facts immediately

**Context:** Every API route identifies the caller by an existing profile (D-039), so "create a profile from a resume" depends on how sign-up works.
**Options considered:**
- Identity: the first magic-link sign-in creates an empty profile tied to the email (one table, and `/me` always resolves); or a separate `accounts` table with a profile created later (fits several profiles per person, but more schema and auth work).
- Save flow: extract and save immediately, then the user edits with `PATCH /me/profile` (one paid call, and a refresh can't lose the draft); or return an unsaved draft the client sends back (nothing stored until confirmed, but a refresh loses it and the resume is sent twice).
**Decision:** The first sign-in creates the profile. `POST /me/profile/resume` extracts into the caller's profile with `profiles.extract_into_profile()`, which checks the profile exists before the paid call. It replaces the facts whole, keeps the filters, stores the resume (forgettable, as before) and records the run against the profile even when it fails.
**Why:** It's the simplest identity model that keeps the D-039 auth seam unchanged, and the user picked it. The cost is that a re-upload erases skill edits, so the web page warns before replacing an existing resume.

## D-053 · 2026-12-14 · LABELING J5: when a "research" claim about a job is supported

**Context:** The judge flagged 2 notes in runs 111/112 that the subagent labeled faithful (D-052). One, 112:1942, is a judge scope error: it read "your cloud experience aligns with the preferred MLOps background" (fit, out of scope) as a job claim. The other, 112:3222, calls a Reducto Machine Learning Engineer job "the research work". The rules didn't settle it: J2 points to `no`, while decision 3 (training models counts as research) points to `yes`.
**Options considered:** Rule 3222 alone (fast, but moves a label toward the judge after seeing its reason, the D-050 pattern); write a general rule first and apply it to every labeled note.
**Decision:** J5 in LABELING. A research claim is `yes` when the header or cited text names research (a Research title or department, "applied research", experiments, new methods), or when the main cited work is training models or new ML methods. It is `no` for a product engineering role where training is one duty among deploying, pipelines and product integration, and research isn't mentioned. Written by Claude at my request and applied by Claude (reasons prefixed `[user rule J5 2026-12-14, applied by Claude]`).
**Applied to all labeled notes:** 10 judgeable notes make a research claim. Under J5, 9 keep their label: Research Engineer titles, "applied research role", an R&D department with experiments, and 2 plants that were already unfaithful. Only 112:3222 changes, faithful → unfaithful. 110:3171 also makes one, but its posting has changed since its run, so it can't be checked; it's skipped by the judge.
**Caveat:** J5 was decided after seeing the judge's reason on 3222, so it's another rule fitted toward the judge (like J1–J4). The flip moved the runs 111/112 calibration from kappa 0.890 [0.717, 1.000] to **0.946 [0.826, 1.000]**, and real notes only from 0.472 [0.000, 1.000] to 0.781 [0.000, 1.000] (n=28, now 2 unfaithful). One remaining disagreement, 112:1942, is a judge error. The judge still may not gate anything (D-052: self-agreement labels).

## D-052 · 2026-12-14 · Planted unfaithful why-notes for judge calibration: written by OpenAI, labeled blind in the queue

**Context:** D-050 needs more negatives before judge_why v2 can be trusted: 3 of 60 real notes are unfaithful, so one note flipping moves kappa by 0.2–0.4.
**Options considered:**
- Who writes the plants: an OpenAI model (the re-ranker's family; about $0.001 a plant); fixed code rules (free and reproducible, but few edit types and easy to spot); Claude in the session (free, but Claude writing negatives for a Claude judge adds self-agreement).
- How they're labeled: mixed blind into my label queue, where my label counts; or unfaithful by construction (faster, but an edit that misses would be labeled wrong).
**Decision:**
- `plant_unfaithful` v1 (gpt-6.2-sol, effort low) changes exactly one claim about the job. It returns a span and a replacement; code applies the edit only when the span occurs exactly once in the note.
- Plants live in `evals/private/planted_notes.jsonl` with keys `<run>:<posting>:p<N>`, never in `matches`.
- The judge judges real notes and plants. The label tool shows a planted posting's plant *instead of* its original, so the two are never side by side.
- llm_runs gets a `plant` purpose (migration 0007).
**Why:** Plants should look like real re-ranker mistakes, and the Claude judge shouldn't be grading Claude's phrasing. Blind labeling keeps calibration about my judgment, and catches plants that missed. The span-and-replacement form guarantees one localized change.
**Caveat:** Plants are a different distribution from real mistakes (one clean edit each), so they test whether the judge catches clear unsupported claims, not its subtle calls. Report agreement on real notes and on plants separately.
**Caveat (overlap, accepted 2026-12-14):** Fresh match runs 111 (`me`) and 112 (`synth-ml`) gave 40 newly written notes. But 31 of their 40 postings were already in the 60-note set that judge_why v2's rules were written from: 14 in run 111 and 17 in run 112. The note text is new; the postings and their cited paragraphs mostly aren't. So this set is less independent than D-050 asked for, and agreement on it may be optimistic. Accepted to keep the cost and labeling load down. A new synthetic profile aimed at different roles would remove the overlap (about $0.05 plus 20 more labels).
**Run (2026-12-14):** 12 plants, 6 per run: years ×4, skill ×4, level ×3, role_type ×1. None for remote, location or pay. Cost: match runs $0.077, planting $0.027.
**Labels (user's choice, 2026-12-14):** A Claude subagent labeled all 40 blind, reading only LABELING's judge section and an anonymized queue (ids N01–N40, plants in place of their originals). It never saw the judge prompt, any verdicts, or the plant file. Reasons are prefixed `[claude-subagent]`. So this is self-agreement again (a Claude labeler and a Claude judge), and D-050's bar of at least 20 notes labeled blind by me is **not** met. The subagent flagged 12 of 12 plants and 1 of the 28 real notes.
**Result (judge_why v2 unchanged, 40 new notes, runs 111/112):**
- All 40: kappa **0.890 [0.717, 1.000]**, raw agreement 0.950 [0.875, 1.000]. Catches 13 of 13 unfaithful; 13 of its 15 flags are right.
- Plants: the judge flagged 12 of 12.
- Real notes only: kappa **0.472 [0.000, 1.000]** (n=28, 1 unfaithful). The judge made 2 false flags (112:1942, 112:3222) and no misses.
- The interval clearing 0.6 comes from the plants. On real notes the evidence is still thin: 1 negative, and 2 false flags out of 28.
- My predictions: kappa 0.7 (got 0.890), 10 of 12 plants caught (got 12), interval below 0.6 (got 0.717).
- Spend: judge $0.0970.
**Status:** The judge reliably catches a clear one-claim edit. It still may **not** gate anything. The labels are self-agreement, and its false-flag rate on real notes (2 of 28) is unexplained. Next: read the 2 false flags (wording rule or real labeler miss?); I label at least 20 notes blind.

## D-051 · 2026-12-13 · Extract only never-extracted postings after a prompt bump (`make extract NEW=1`); older facts stay

**Context:** After `extract_posting` v5, every open posting counted as stale: 4,668 had v1 facts and 695 had none (about $4–4.60 to re-extract all). Haiku 5.5 is already the cheapest Claude model, and 65% of the v1 postings are track `other` only, which matching demotes to 0.25 (D-022).
**Options considered:** Re-extract everything (~$4–4.60); skip v1 `other`-only postings (~$1.75–2.00); the Batches API at 50% off (~$2.00–2.30 for all, but new code on the queue and repair path); a title prefilter (cheapest, but a wrong rule hides real roles, against D-004); only the never-extracted postings (~$0.55).
**Decision:** `--new-only` / `NEW=1` enqueues only postings with no `posting_facts` row. Postings with older-prompt facts, or edited since, keep their existing facts. The default `make extract` still re-extracts everything stale.
**Why:** It's about 8x cheaper now, and new postings arrive at a few dozen a day, so ongoing cost stays at cents. The cost: matching mixes v1 and v5 facts (v5 is better on holdout seniority +0.132 and remote +0.103, D-048), and edited postings keep facts for their old text.
**Revisit if:** match quality on older postings matters (re-extract the engineering-track v1 postings, ~$1.30), the next full re-extraction is due (then build the batch path), or edited postings show wrong pay or seniority.

---

## D-050 · 2026-12-13 · judge_why v2 applies LABELING J1–J4; perfect agreement on the 60 notes, but not yet trusted to gate

**Context:** judge_why v1 fell below the kappa bar (D-049); all its false flags were stricter wording calls than my rules J1–J4.
**Change:** v2 = v1 with the "stronger claim" rule extended (calling a required skill "a plus"; calling an individual-contributor role a people-management role) and three new rules: paraphrase that keeps the meaning is supported; "N+ years" states an N-year minimum; with no level named, a level that follows from the stated years (LABELING's 2–4 → mid, 5–7 → senior, 8+ → staff) is supported. Examples deliberately not taken from the 60 calibration notes. Same model (claude-sonnet-5-5) and effort. Two tests in `test_eval_judge.py` now derive the verdict key's version from the loaded prompt instead of hardcoding v1.
**Result (same 60 notes, runs 98/108/110):**
- v2 first pass: kappa 0.792 [0.000, 1.000], 1 disagreement. v1's two false flags J1/J4 were meant to remove ("mid-level" from years, "five-year minimum") both passed. The disagreement was a claim nobody had checked: note 108:569 calls the job "a platform role", while the cited text describes an AI Engineer building agent tools and runtime. I judged that claim unfaithful and relabeled 108:569.
- After that relabel (labels: 57 faithful, 3 unfaithful): **v2 kappa 1.000, raw agreement 1.000**; v1 on the same labels: kappa 0.733 [0.000, 1.000], raw 0.967, 2 false flags. The [1.000, 1.000] interval is the bootstrap collapsing on perfect agreement, not certainty.
- Spend: v2 judging $0.1368.
**Decision:** Keep v2 as the judge prompt. Do **not** let it gate anything yet, although the tool's point-value check says it may.
**Why not trusted yet:**
- *Fitted to the test:* v2's rules were written from these same 60 notes, and there is no separate judge test set.
- *Labels moved toward the judge:* 2 of the 3 unfaithful labels (98:4690 and 108:569) were decided after I had seen the judge's reasons. That is the opposite of blind calibration, and it inflates agreement.
- *Self-agreement:* about 48 labels are a Claude subagent's, and the judge is Claude.
- *Only 3 negatives:* one note flipping moves kappa by roughly 0.2–0.4.
**To trust it:** new notes the judge rules were not written from (fresh match runs or another profile); at least 20 labeled by me blind, before seeing any verdicts; deliberately unfaithful notes (one claim changed) so there are enough negatives. Then rejudge with v2 unchanged and require the kappa interval, not only the point value, to clear 0.6.

## D-049 · 2026-12-13 · First judge calibration: judge_why v1 does not meet the kappa bar (self-agreement labels)

**Context:** DESIGN §6 lets the LLM judge (judge_why v1, claude-sonnet-5-5) gate anything only once Cohen's kappa with hand labels is ≥ 0.6. Notes: 60 why-notes from match runs 98 and 108 (profile `me`, 2026-11-25) and 110 (a new synthetic profile `synth-ml`, 2026-12-13), 60 distinct postings. Run 109 (a rerun of `me` on the same 20 postings as 108) was judged but not labeled.
**Options considered:** Label all 60 myself; a separate Claude subagent labels them; I label a subset. I chose the subagent (no access to the judge prompt or verdicts; reasons prefixed `[claude-subagent]`). I then decided four line-drawing rules (LABELING J1–J4) after seeing the judge's reasons on four notes, and Claude applied them to the 11 borderline notes (reasons prefixed `[user rules 2026-12-13, applied by Claude]`). So the labels are Claude's, except where my rules settled a case.
**Result (n=60):**
- Cohen's kappa 0.550 [0.000, 1.000]; raw agreement 0.950 [0.883, 1.000]. **Below the 0.6 bar: the judge may not gate anything.**
- Labels: 58 faithful, 2 unfaithful. The judge catches both unfaithful notes (2/2) but only 2 of its 5 flags are right: it flagged 3 notes the labels call faithful, all over strict wording (two "mid-level" inferred from years, against J1; one "five-year minimum" for "5+ years", against J4).
- Before the rules (pure subagent labels): kappa 0.314 [0.000, 0.792], 4 false flags, 1 of which (98:4690, "a management role") I then ruled unfaithful.
- Spend: judge $0.0936 (runs 109, 110) + $0.0878 (runs 98, 108) = $0.18; prep (rerank runs 109, 110 and the synthetic profile) $0.076.
**Caveats:**
- *Self-agreement:* ~49 labels are a Claude subagent's, not mine, and the judge is Claude. A high kappa would not have shown the judge matches my judgment; this low one mainly shows a different line on wording.
- *Too few unfaithful notes:* 2 of 60. Kappa's interval spans almost everything; one note changes it a lot.
- *Informed relabel:* I saw the judge's reasons on 4 notes before deciding J1–J4.
**Next:** a judge_why v2 that applies J1 and J4 (don't flag inferred levels or "5+ years" as a minimum), then rejudge (cheap); add deliberately unfaithful notes (one claim changed) to get enough negatives for kappa to mean something; I hand-label a subset so at least part of the calibration is human.

## D-048 · 2026-12-13 · First holdout run: v1 vs v5, paired on the 40 holdout postings

**Context:** v2–v5 were written against the 160 dev labels only. The 40 holdout postings were labeled blind by a separate Claude subagent (`labeler = "claude-subagent"`, no prefill). It read only LABELING.md, SKILLS.md, the label schema and tool, the manifest and the snapshots; no prompts, reports, cache, model outputs or dev labels. 14 of 40 labels have unsure fields (15 fields, mostly track). Question: do the dev gains of v5 over v1 hold on postings no prompt was fitted to?
**Options considered:** Label the holdout myself (cleanest, slowest); a separate Claude labeler (fast, keeps the holdout away from the prompt work, but same-family bias); label half myself.
**Decision:** Separate subagent labeler, results read as an optimistic bound on skills and track. One run each of v1 and v5 on holdout; aggregates only, no per-posting outputs read.
**Result (holdout, paired v5 − v1, n=40, 95% bootstrap CI):**
- Clearly better: seniority_accuracy 0.868 → 1.000, +0.132 [+0.027, +0.250]; remote_accuracy 0.897 → 1.000, +0.103 [+0.025, +0.205].
- Not clear (interval touches or spans 0): required_skill_recall 0.656 → 0.721, +0.066 [−0.017, +0.137]; preferred_skill_recall +0.123 [−0.019, +0.255]; track_jaccard +0.097 [+0.000, +0.221]; salary precision and recall +0.062 [+0.000, +0.222]; visa +0.025 [+0.000, +0.075]; required_skill_precision −0.021 [−0.088, +0.049]; locations +0.008.
- Same direction as dev on every main metric, and no metric got worse. The required-skill-recall gain is about half the dev one (v1→v4 on dev: +0.138 [+0.084, +0.197]) and not clear at n=40. v5 on holdout: required recall 0.721 [0.641, 0.797] and precision 0.830 [0.750, 0.898], both under target on the point value, but both intervals include the target.
- Spend: v5 $0.0382, v1 $0.0299.
**Caveats:**
- *Same-family labels:* on dev, Claude-made labels agreed with the Haiku extractor about 0.1 more on required skills and track (D-042 follow-up). The holdout skills and track numbers are likely optimistic.
- *Unsure fields are unscored:* the hardest postings drop out of the metrics they're unsure on (track is scored on 31, seniority on 38). The 1.000s describe the easier cases only.
- *Collapsed intervals:* n is small and v5 is all-correct on several fields, so the bootstrap intervals collapse to 0 at one end (e.g. [+0.000, …]). Read those as "not shown", not as a lower bound of exactly 0.
- *Holdout is now spent for v5:* don't tune prompts against these numbers. The labeling agent's list of rule gaps came from holdout postings; any new LABELING rule must be justified from dev and applied to both splits.

## D-047 · 2026-12-10 · extract_posting v5: skip pay with no currency (LABELING decision 18)

**Context:** v4 turned the Black Forest Labs pay line "Compensation : 172K-220K base + equity" (job in Freiburg/Zurich, no symbol or code) into two USD ranges, the only invented salary on dev (invented_salary_rate 0.011, target 0).
**Options considered:** Skip the range; infer the currency from the job's country (EUR or CHF here, and the posting lists two countries); keep USD.
**Decision:** v5 = v4 plus one rule: with no currency symbol and no code, skip that range; if none are left, `ranges: []`. Same model and effort. Baseline stays v4.
**Result (dev, n=160, paired vs v4):** invented_salary_rate 0.011 → 0.000, −0.011 [−0.034, 0.000]; no metric changed clearly (salary precision +0.022 [−0.030, 0.080], recall +0.000 [−0.040, 0.034]; every other interval spans 0 and is within the v4 rerun noise). Black Forest Labs now has no ranges, matching its label. The gate passes; $0.1428.
**Caveats:** the rule's example is the dev posting itself, so dev can't tell us whether it generalises; only one dev posting exercises it. The invented-salary target is met on this run but not shown to be met reliably (the interval reaches 0 from one posting).

## D-046 · 2026-12-10 · extract_posting v4 becomes the gate baseline; per-metric regression drops from measured run-to-run noise

**Context:** Error analysis of v1 on the 160 dev labels (`evals/private/error_analysis_notes.extract_posting.v1.md`) found 9 cause types. The biggest were skipped soft-skill codes (OWN, COMMS, PRODUCT, LEAD, DOMAIN), seniority left `unknown` although `years_min` was found, two kinds of track errors, and location formatting. Three prompt revisions followed:
- **v2:** all fixes plus LABELING decisions 6, 8 and 12–17. The gate failed: the new "Remote anywhere → remote" rule misread Ashby's `remote: yes` flag on hybrid roles (ats_remote_accuracy −0.116).
- **v3:** fixed that flag. The gate failed again: PRODUCT (precision 0.51) and LEAD (0.55) were over-tagged.
- **v4:** narrowed PRODUCT to judging what to build and LEAD to leading engineers, and required evidence to be the asking sentence.

v4 vs v1 (paired, n=160), with every interval above 0: required-skill recall +0.138, seniority +0.076, salary recall +0.115, salary precision +0.071, preferred recall +0.158, locations +0.049, visa +0.032. No metric is clearly worse. Three uncached reruns of v4 showed the model's run-to-run noise: track_jaccard varied 0.835–0.872 and preferred_skill_precision 0.638–0.716, and comparing reruns of the *same* prompt produced paired intervals entirely below 0 that tripped the flat 0.02 rule.
**Options considered:**
- Keep v1 as the baseline and the flat 0.02 rule (reruns can fail the gate).
- Average several runs per prompt version (2–3× the cost of every eval).
- Make v4 the baseline and set per-metric minimum drops from the measured rerun differences.
**Decision:** v4 is the baseline (its committed report is the first of the three runs). min_drop is 0.05 for track_jaccard, remote and salary precision and recall, and 0.10 for preferred_skill_precision; the rest stay at 0.02. Targets v4 reaches (remote ≥ 0.95, required-skill recall ≥ 0.75, seniority ≥ 0.85) now block. Approved by me in conversation, 2026-12-10.
**Why:** The paired bootstrap resamples postings but treats the model's answers as fixed, so its interval leaves out the model's own variation. A gate that fails a rerun of an unchanged prompt would train me to ignore it. Each override is about the largest difference a plain rerun produced. v4's gains are several times that noise, so they are real.
**Caveats:**
- **Possible overfitting to dev.** v2–v4 were tuned on the same 160 dev postings, so some of the gain may not carry over; `make eval-holdout` before a release is the check.
- **Pay with no currency (LABELING decision 18):** v1–v4 still assign USD to it, which is the 1 "invented pay".
- **Version-5 rows in `llm_runs`.** The deliberate-bad-prompt demo (branch `demo/bad-prompt-gate`, never merged) also uses version 5, so `llm_runs` has demo rows for v5. The eval cache is keyed by prompt hash, so the next real v5 doesn't collide.
- **The v4 cache holds the third run.** `make eval` for v4 from cache would rewrite the committed report with run-3 numbers; don't commit that rewrite.
**Revisit if:** a deliberate bad change slips through these drops, or more runs show a wider spread (then average runs instead).

## D-045 · 2026-12-10 · Labeling rules 15–17: non-engineering Leads, "All Levels", early-career

**Context:** Re-checking the 20 blind dev labels (D-042 follow-up) left three seniority cases the rules didn't settle: a "People Operations Lead" with 5+ years and no reports, a posting titled "All Levels" that describes Senior and Staff only as growth paths, and a "Research Fellow" for "early-career researchers".
**Options considered:** Lead outside engineering: `staff_plus` (the Lead rule as written) or `senior` (from the years). All Levels: the lowest named level (`senior`), `mid`, or "no stated level". Early-career: `junior` or `unknown`.
**Decision:** 15 → a non-managing Lead is `staff_plus` in any function. 16 → "All Levels" and growth-path levels are not a stated level; years decide, else `unknown`. 17 → "early-career" and early-career fellowships are `junior`. Added to LABELING.md (Seniority section and decisions table).
**Why:** 15 matches how the prefilled labels already treat non-engineering Leads (three `staff_plus`), so the set stays consistent. 16: taking `senior` from a growth path would overstate the bar for an entry-level applicant, and nothing else names a level. 17: "early-career" is the same signal as "new grad".
**Revisit if:** matching shows non-engineering Lead roles ranked as too senior for users, or "All Levels" postings become common enough that `unknown` hides a useful signal.

## D-044 · 2026-12-10 · Absolute eval targets block only once a baseline reaches them

**Context:** The first full dev report (extract_posting v1) misses 7 of the DESIGN §6 targets (seniority 0.79, remote 0.86, required skills 0.72/0.60, salary 0.78/0.80, one invented salary). With every target blocking, committing the honest baseline turns CI red until some later prompt meets all seven, likely weeks.
**Options considered:** Commit and accept red CI (honest, but a long-red CI gets ignored, the D-035 problem again); regressions block and targets block only once reached; lower the thresholds to v1's values (quietly redefines "good" as "what we have").
**Decision:** The regression rule always blocks. An absolute target blocks only when the baseline's report (thresholds.toml `baseline`) meets it; otherwise the gate prints "not reached yet" and passes. Promoting a version that meets a target as the new baseline makes that target a floor for every later version. Thresholds themselves are unchanged.
**Why:** TODO (write this yourself: why "don't get worse" should block now, and why a reached target should become a floor).
**Revisit if:** a target stays unreached for many versions (then the target or the approach needs rethinking, not the gate), or a new baseline is promoted that drops below a target the old one met (the regression rule catches clear drops, but not slow ones across several promotions).

## D-043 · 2026-12-10 · Labeling rules 7, 12–14: per-location pay rows, alternative skills, overall years, local "$"

**Context:** Labeling the full dev split (and the pre-label drafts, D-042) hit four cases the rules got wrong or didn't cover. All 72 dev pay rows except one already named their location, blind labels included, which contradicted decision 7 as written. The agents handled "Python or C++" inconsistently (some required, some preferred), read "5+ years, 2+ in RL" as 5 against a literal "lowest number" rule, and kept USD for a North Vancouver range under "'$' is USD".
**Options considered:** Decision 7: keep one empty-location row, or repeat the range per location (scores the same). Alternatives: all required (overstates: a C++ candidate looks like they miss PY), all preferred, or skip. Years: overall number or lowest number. Bare "$" abroad: always USD, the local dollar, or skip the range.
**Decision:** 7 → repeat the range once per location it covers (empty location only when the posting lists none). 12 → every named alternative with a code goes in preferred. 13 → years_min is the overall number; "lowest" applies only to alternatives. 14 → a bare "$" is the dollar of the job's country. Written into LABELING.md and the prelabel draft; existing labels that break them are fixed in the labeling tool, not by script.
**Why:** Rule 7 follows how I actually label, and the metric scores both forms the same. Alternatives aren't requirements of any one skill, and overstating requirements hurts matching more than understating. The overall years figure is the bar a candidate reads. A Canadian employer's "$" is CAD, so USD there is a wrong label, not a cautious one.
**Revisit if:** error analysis shows many "unsure" marks on these fields, or matching quality suffers because skills listed as alternatives never count as required.

## D-042 · 2026-12-10 · Pre-label suggestions from a separate model, offered only after 20 blind dev labels

**Context:** Labeling 160 dev postings blind is the bottleneck for M3: 5 were done after a week, and the gate (D-035), the v1 baseline and error analysis all wait on the full dev split. Starting each form from a model's draft is faster, but anything shown before the person decides can pull the gold label toward it (anchoring).
**Options considered:** Blind only (unbiased, but slow enough that the split may never get finished); prefill from the extractor's own output, `extract_posting` v1 on Haiku (free with the eval cache, but anchors gold on the model under test, so every missed error counts as a hit and inflates v1's score); prefill from a separate prompt and model that follow LABELING.md (costs about one Opus call per posting, and its errors overlap less with v1's).
**Decision:** A separate prompt, `prelabel` (Opus 5.5, `prompts/prelabel.vN.md`), drafts labels for unlabeled dev postings (`make prelabel`). The labeling tool offers a draft only after 20 dev labels were made blind; the holdout is always blind; "unsure" is never prefilled. Drafts pass the same validation as hand labels or are dropped. Each saved label records where its starting values came from in `PostingLabel.prefill` (`null` = blind). Drafts are gitignored and never scored.
**Why:** Prefilling from the extractor would turn the eval into the model agreeing with itself on exactly the fields where labels matter most. A different model following my rules, including the D-033 rules v1 gets wrong, keeps those errors visible. The 20 blind labels and the `prefill` field make anchoring measurable instead of assumed away: v1's accuracy on blind and prefilled items can be compared. The holdout stays blind because it is the final check before a release.
**Revisit if:** v1 scores clearly higher on prefilled than on blind dev items (interval of the difference excluding zero), which means drafts are pulling labels toward the model; I accept a draft field unchanged so often that checking looks skipped; or prelabel and v1 turn out to make the same mistakes (then compare with a model from another provider).
**Follow-up (2026-12-10):**
- **Where the drafts came from.** The 140 drafts came from Claude Code agents following `prompts/drafts/prelabel.v1.md`, not from `make prelabel`, so they have no `llm_runs` rows and can't be reproduced.
- **What the first check showed.** The first anchoring check (`make anchoring`) found prefilled > blind on 9 metrics, but the blind labels themselves broke the rules: visa inferred instead of `unstated`, levels and office policy guessed, and template-like skills.
- **The fixes.** Visa, seniority and remote on the 20 blind labels were corrected with a quoted sentence and a rule for each change (Claude, at my request). Skills on all 20 were relabeled by Claude at my request, with source paragraphs in the label notes.
- **Track and locations.** Locations on the blind 20 were fixed to the written format rules. Track was also set by Claude at my request (9 changes), agreeing with v1 on 9 of 11 disagreements.
- **What that means for the comparison.** The blind group's skills and track are therefore Claude-made and no longer an independent check. Visa, seniority, remote, years and locations remain a fair blind-vs-prefilled comparison, except 4 judgment calls Claude also made (seniority for atlas, fieldguide and goodfire; remote for togetherai). Skill and track metrics in the anchoring table no longer test anchoring.
- **Same-family effect.** After the skills relabel, v1's required-skill precision on the blind 20 rose from 0.348 to 0.902, above the 0.794 on labels I reviewed (diff −0.108 [−0.184, −0.039]). A same-family labeler measurably inflates agreement with v1; track showed the same (−0.129 [−0.218, −0.040]).
- **Conclusion (closed 2026-12-10).** The first gaps were mostly rule drift in the blind labels, not anchoring: visa went from 4/18 to 18/18 by applying the written rule alone. Whether drafts anchored the 140 prefilled labels is **unresolved**: seniority, remote, track and locations on the blind 20 were corrected only where v1 disagreed, which raises v1's blind score by construction, so the blind group is no longer a clean control. The clean test, if it's ever needed: re-label 20 random prefilled postings blind and compare with my prefilled labels on the same postings (paired). Practical consequence: never let a Claude model write gold labels unreviewed for a Claude extractor.

## D-041 · 2026-12-04 · snake_case on the wire, camelCase in TypeScript, converted only in the web API client

**Context:** FastAPI/Pydantic emits snake_case JSON; TypeScript convention is camelCase.
**Options considered:** Keep snake_case in TS (no conversion, un-idiomatic); camelCase aliases in Pydantic (changes the contract for every consumer, including the CLI and evals); convert keys in one place on the web side.
**Decision:** `web/src/lib/api/case.ts` converts keys (never values) deeply; `client.ts` camelizes every response before the Zod parse and snake-cases request bodies. Zod schemas are camelCase. Enum values and skill codes stay as-is (`forward_deployed`, `llm_apis`).
**Why:** The API stays Python-shaped for every other consumer, TS stays idiomatic, and the conversion is one tested file. The cost: data-keyed maps (`{"llm_apis": 12}`) would be mangled, so the API returns lists of `{code, count}`; keys like `top_5` don't round-trip.
**Revisit if:** TS types get generated from FastAPI's OpenAPI schema, or an endpoint genuinely needs a data-keyed map.

## D-040 · 2026-12-04 · Web fetches the API from server components; the API URL is a server-only env var

**Context:** `web/` needs the FastAPI base URL, and sign-in will add a token to every API call.
**Options considered:** `NEXT_PUBLIC_API_URL` with client-side fetching (URL and token in the browser, CORS needed); server-only `JOBRADAR_API_URL` used by server components; a Next route-handler proxy (same secrecy, an extra hop for no benefit yet).
**Decision:** Server components call the API through `web/src/lib/api/client.ts`, which imports `server-only`, reads `JOBRADAR_API_URL` at request time and validates every response with Zod. Interactive pieces (feedback buttons, streaming) go through server actions or route handlers, not straight to FastAPI. npm with a lockfile, Node 22 (`web/.nvmrc`).
**Why:** Token and URL stay out of the bundle, there's one choke point for validation and errors, and pages render with data on first paint. `next build` needs no backend because routes render per request.
**Revisit if:** a page needs frequent client-side refetching, or web and API move to the same origin.

## D-039 · 2026-12-04 · Auth seam: one dependency, a dev header stub that fails closed

**Context:** Magic-link sign-in comes later in M4, but the UI needs authenticated routes now.
**Options considered:** No auth until sign-in exists (UI can't be built); a dev stub behind one flag (one forgotten variable from open in production); a stub needing two opt-ins and defaulting to off.
**Decision:** `api.deps.current_profile` alone decides who the caller is. The stub reads `X-Dev-Profile` and needs both `JOBRADAR_AUTH_MODE=dev_header` and `JOBRADAR_ENV` = dev or test. `JOBRADAR_ENV` defaults to production, where settings refuse dev auth; with nothing set every user route is 401. `make api` sets both and binds to 127.0.0.1.
**Why:** Forgotten config fails closed, and magic link later replaces one function without touching routes.
**Revisit if:** sign-in lands (remove the stub or keep it test-only).

## D-038 · 2026-12-04 · API shape: /me routes, no descriptions, the posting page returns only cited paragraphs

**Context:** The web app needs profile, feed, posting detail and feedback. Posting text belongs to employers; profiles are personal data.
**Options considered:** Full description on the posting page (republishes it); nothing, link out (users can't check fields); only the paragraphs the facts and why-note cite.
**Decision:** Feed items carry extracted fields and the original `url`, never text. The posting page returns facts with evidence ids plus only the cited paragraphs (paragraph 0 rebuilt as extraction rendered it), none when facts are stale. Routes are `/me/...`; sync handlers over psycopg, one connection per request; shapes reuse the pipeline's Pydantic models. Full contract in `docs/API.md`.
**Why:** Users can check every field against its source without us republishing the posting. Stale citations point at changed text, so hiding them beats highlighting the wrong sentence. Identity stays out of URLs and access logs.
**Revisit if:** cited text gets too close to the whole posting (measured 2026-12-04: median 19% of characters, p90 36%, p95 41%); then return evidence sentences only. Add a pool when traffic justifies it.

## D-037 · 2026-12-04 · Feedback is an append-only log with provenance copied onto each row

**Context:** Feedback on cards, emails and posting pages becomes eval data: relevance grades for NDCG and field corrections for extraction. Users double-click and change their minds.
**Options considered:** One mutable row per (profile, posting), latest wins (loses history and what was shown); an append-only log with latest-wins as a query; only foreign keys to `posting_facts`/`llm_runs` (smaller, but those rows get overwritten or trimmed).
**Decision:** `feedback` (migration 0005) is append-only. The server looks up provenance at click time and copies it onto the row: extraction prompt, model and content hash; re-rank prompt and model; for `wrong_field` the shown value. A client UUID unique per profile makes retries idempotent (same id, different body → 409). Relevance maps to eval grades not_relevant 0, good_match 2, applied 3; nothing maps to 1. `wrong_field` uses the `LabelField` names. A composite FK to `matches` proves a card's posting was in that run.
**Why:** A label is only valid for the text and prompts it judged, and both get overwritten over time, so the row carries them. A log keeps when an opinion changed and what was seen; latest-wins can be recomputed, an overwritten row can't. Feedback isn't blind (the user saw rank and why-note), so the run link keeps that context for any export.
**Revisit if:** users need undo (add a retraction kind), or an export shows feedback is too position-biased to use as relevance labels.

## D-036 · 2026-12-04 · extract_posting v2: visa "authorized to work" → no, Bay Area region → SFO-BA (draft, not yet evaluated)

**Context:** D-033 set two labeling rules that differ from prompt v1: "Must be authorized to work in the US" on its own is visa `no` (v1: `unstated`), and the SF Bay Area as a region is `SFO-BA` (v1 writes its own spelling). Until a prompt adopts them, v1 is scored wrong on those postings by design. There is no v1 baseline yet because dev labels are still being made.
**Options considered:** Leave v1 and accept the misses; adopt both rules in one new version that changes nothing else; adopt them in two versions (cleaner attribution, twice the eval runs, and the rules touch unrelated fields anyway).
**Decision:** v2 adds exactly these two rules; model, settings and every other line are unchanged. It lives in `prompts/drafts/`, which the loader, the extract worker and the gate don't read (the loader's glob isn't recursive; a test pins this). Promotion: v1 baseline report first, then move the file into `prompts/`, `make eval ARGS="--prompt-version 2"` on dev, and compare with v1 by paired bootstrap.
**Why:** One concern per version keeps the before/after a measurement of these two rules alone. A v2 in `prompts/` would immediately become the worker's default (re-queueing every posting for re-extraction) and make the gate demand reports that can't exist yet.
**Revisit if:** the paired comparison's interval overlaps zero on visa or locations, another field regresses, or the `SFO-BA` rule makes the model collapse named Bay Area cities into the region.

## D-035 · 2026-12-04 · The eval gate activates only when the dev split is fully labeled

**Context:** The CI gate (`make eval-gate`) went active as soon as one dev label existed. Labeling 160 dev postings takes many sessions, and every batch changes the labels' sha256 and item count, so CI went red until a fresh `make eval` report was committed over a half-labeled, unrepresentative subset.
**Options considered:** Activate on any label (red CI throughout labeling, which teaches people to ignore it); activate at a minimum count such as 50 (still red after each later batch, and biased toward whatever was labeled first); commit a fresh report with every label batch (a `make eval` per batch and churning reports); activate only when every dev manifest item has a label.
**Decision:** The gate is inactive (exit 0, `gate inactive: k/n dev items labeled; activates when every dev item is labeled`) until every dev item in the manifest has a label in `evals/data/dev/labels.jsonl`. Labels whose key isn't a dev manifest item don't count and are listed as a warning. The holdout plays no part. Once active, stamps, thresholds and the regression rule are unchanged.
**Why:** CI stays green while labeling happens gradually, and the first report the gate checks covers the whole stratified dev sample, so its metrics and confidence intervals mean what DESIGN §6 intends. Skips in the labeling tool aren't saved, so a posting that should be dropped (e.g. an internship that slipped through) blocks activation until it is labeled or removed from the golden set.
**Revisit if:** an item has to be permanently excluded (add a saved exclusion that the gate and the runner both honor), or labeling stalls well short of 160 and a smaller but complete split is wanted.

## D-034 · 2026-11-29 · Pay agreement compares pay type and uses an hourly tolerance

**Context:** The ATS cross-check (`validate._agrees`) compared currency and min/max within $5,000 only. A yearly tolerance applied to hourly figures made $50/hr "agree" with $4,000/hr, and an OTE range could "agree" with a base-salary range of the same numbers. The eval metrics had already fixed this on their side (D-027), so production and evals disagreed on what "the same pay" means.
**Options considered:** Leave production as is and fix only the metrics (two definitions); convert hourly to yearly before comparing (same effect, more code); one shared `validate.pay_tolerance(pay_type)` used by both, plus a pay-type check.
**Decision:** `_agrees` requires the same currency **and pay type**, within `pay_tolerance`: $5,000 for annual base and OTE, $5,000 / 2,080 h ≈ $2.40/hr for hourly. `evals/metrics.py` imports the same function.
**Why:** A disagreement triggers the repair retry and sets `pay_disagreement`; a false "agree" hides a real misread, a false "disagree" wastes a retry. One function keeps the eval measuring exactly what production checks. Rows extracted before this change keep their stored flags until re-extracted.
**Revisit if:** many postings publish hourly ranges wider than the tolerance allows for rounding (e.g. "$50-$60/hr" written as "$50-$59.99").

## D-033 · 2026-11-29 · Labeling decisions for the golden set

**Context:** Eleven cases in docs/LABELING.md needed a call before labeling, each with the v1 prompt's behavior as the proposed default.
**Options considered:** Per case, the v1 behavior or a different rule (full table in LABELING.md, "Decisions").
**Decision:** Senior/Staff → `senior`; internships and co-ops excluded from the golden set and from every match feed (`roles.is_internship`, a whole-word title match used by the sampler and by `match.stage1` before the user's filters, and the set was redrawn before any label existed: 4,541 candidates, 41 of the earlier 200 kept, no split changes); new grad → `junior`; research only when the main job is training models or new methods; Solutions Engineer → `forward_deployed`; one-sided pay, monthly and weekly pay skipped; "must be authorized to work in the US" alone → visa `no`; a place-less range → one empty-location row; the SF Bay Area as a region → `SFO-BA`; "sponsorship considered case by case" → `yes`; player-coach managers with direct reports → `manager`.
**Why:** These are the product owner's definitions, so labels follow them rather than the model's habits. Two of them differ from prompt v1 (visa "authorized to work" and `SFO-BA`), so v1 will be scored wrong on those postings until a new prompt version adopts them, which makes them clean first targets for error analysis.
**Revisit if:** error analysis shows a rule is ambiguous in practice (many "unsure" marks on one field), or users read a label differently than intended (e.g. visa `no` hiding roles that would in fact sponsor).

## D-032 · 2026-11-29 · A separate test database, created by `python -m jobradar.testdb`

**Context:** `make test` ran against the dev database, so tests competed with 4,668 real postings and could in principle touch them. Creating a second database with `docker exec ... createdb` works locally but not in CI, which has no Compose stack.
**Options considered:** Keep one database and clean up after each test (slow, and one bad cleanup touches real data); `docker exec` from the Makefile (local only); a small Python step that connects to the server's `postgres` maintenance database and creates `jobradar_test` if missing.
**Decision:** `make test` points `DATABASE_URL` at `jobradar_test`; `make test-db` runs `python -m jobradar.testdb` (psycopg only), then migrates it. With no reachable server it says so, migrations are skipped, and the database tests skip themselves.
**Why:** Tests should never be able to see or slow down on dev data. Using the same driver as the app means one path works on a laptop and in CI, with nothing to `exec` into.
**Revisit if:** tests need parallel workers with a database each, or CI gains a Postgres service and the skip path hides real failures.

## D-031 · 2026-11-29 · LLM judge for why-notes: Sonnet, cited paragraphs only, gates nothing until kappa ≥ 0.6

**Context:** PLAN M3 wants a judge for "is each why-it-matches note faithful to the posting", and DESIGN §6 lets a judge gate anything only once its Cohen's kappa against my labels is ≥ 0.6.
**Options considered:** The re-ranker's own model (cheap, but a model tends to approve its own phrasing); the Haiku extractor (weaker than the writer it checks); `claude-sonnet-5-5` (other family than the GPT re-ranker, stronger than the extractor). For the input: the whole posting, or the header plus only the cited paragraphs.
**Decision:** `prompts/judge_why.v1.md` on `claude-sonnet-5-5` ($2 / $10 per MTok). It sees the header and the paragraphs the note cites, never the profile, and returns `{faithful, unsupported_claims, reason}`, validated in code (`faithful` is true exactly when the list is empty, `reason` non-blank; anything else is an `invalid` llm_runs row, no verdict). The call is `sensitive` (D-020). Verdicts are keyed by judge prompt version; notes whose posting changed after the run are skipped. `make judge-calibrate` reports kappa with a bootstrap CI, raw agreement and the confusion matrix. The judge gates nothing until kappa ≥ 0.6.
**Why:** A claim true somewhere else in the posting but not in what the note cites is still unsupported: that is D-021's grounding rule, checked by meaning instead of by id. Keeping the profile out keeps personal data out of one more prompt and keeps the question about the posting. An uncalibrated judge is just one more model nobody has measured.
**Revisit if:** kappa stays below 0.6 after a prompt revision (try the whole posting, or a different model), or the judge's cost per note makes judging every run too expensive.

## D-030 · 2026-11-29 · Matching eval: linear-gain NDCG@10 within the run, precision@5 at grade ≥ 2, stage-1 vs final

**Context:** Ranking quality needs hand labels (grade 0–3 per posting per profile), and there will be only a handful of profiles and partial labels.
**Options considered:** Exponential gain (2^grade − 1) vs linear gain; an ideal ranking over every labeled posting vs only this run's; hiding unlabeled items vs scoring them 0 and reporting coverage; labels keyed by match run vs by (profile, posting).
**Decision:** NDCG@10 with gain = grade and a log2 discount, ideal = the run's own labeled items sorted by grade, unlabeled = 0, plus a condensed NDCG (unlabeled removed) and `coverage@10` so missing labels are visible. precision@5 counts grade ≥ 2 ("would open") and divides by min(5, matches). Labels are keyed by (profile, stable posting key), so they carry over to later runs. The same metrics are computed for `stage1_rank`, and final − stage1 is the re-ranker's measured value. Profiles are the unit of n; one profile gives no interval.
**Why:** With four grades, exponential gain makes one "would apply" worth seven "maybe"s, which overweights my noisiest call. Scoring within the run measures ordering, which is what the re-rank changes; candidate recall is a different question. Keying by posting means a new re-rank prompt can be scored without relabeling. The stage-1 comparison is the number that says whether the paid re-rank call is worth it.
**Revisit if:** there are enough profiles for intervals to mean something, or coverage@10 is routinely low (label deeper, or switch to a recall-style metric).

## D-029 · 2026-11-29 · Eval runs share a DB-free `extract_core` with the pipeline, cache by (prompt sha, model, key, hash), and record as `eval_extract`

**Context:** An eval is only honest if it runs the exact production extraction (call, validate, repair retry, pay decision), but the eval reads snapshots, not the database, and is rerun many times while labels grow.
**Options considered:** A separate eval copy of the extraction logic (drifts from production); running the eval through the queue and DB (needs the DB and real postings that may have changed); refactoring the logic into a DB-free core both callers use.
**Decision:** `extract.extract_core` holds call → validate → repair retry → pay logic; `extract_posting` wraps it with the DB, llm_runs, D-009 ordering and verdict annotation. Behavior is unchanged and every existing extraction test passes unmodified. The runner caches each final outcome in `evals/cache/`, keyed by (prompt file sha256, model, posting key, content_hash); labels are not in the key, so relabeling re-scores for free. The posting key is there because the header (company, ATS hints) is part of the prompt but not of `content_hash`. API errors are never cached and stop the run. Migration 0004 adds `llm_runs.purpose` values `eval_extract` and `judge`.
**Why:** One core means the eval measures what users get. The cache key is everything the outcome depends on, so editing a prompt even without a version bump misses the cache. Separate purposes keep eval spend and failures out of `make cost` and the M2 production checks.
**Revisit if:** run-to-run variance matters enough to need several samples per posting (the cache stores one), or the header gains fields that change without the key changing.

## D-028 · 2026-11-29 · The CI gate: point-value thresholds, paired regressions, and stamps that enforce "bump the version, run make eval"

**Context:** CLAUDE.md says every prompt or model change bumps its version and passes `make eval`, but CI can't run the eval (D-023), so it has to check that someone did.
**Options considered:** Judge thresholds on the CI lower bound (much stricter than the targets I wrote); on the point value. For regressions: any drop; a drop whose paired CI is below 0; that plus a minimum size.
**Decision:** Absolute thresholds are DESIGN §6's numbers, checked on the point value, with the CI shown beside them (`evals/thresholds.toml`). A thresholded metric with no data fails. A regression is a paired-diff CI whose upper bound is below 0 AND a drop of at least `default_min_drop = 0.02`. The 0.02 was proposed by Claude, not taken from DESIGN; I confirmed it on 2026-11-29. With no dev labels the gate prints "gate inactive" and passes. Otherwise the committed report must match the files on disk: prompt sha256, the model in the prompt frontmatter, manifest sha256, dev labels sha256, and full label coverage (no `--limit` reports).
**Why:** The targets are stated as plain numbers, so a lower-bound rule would quietly be a stricter rule than the one I set. A drop whose interval overlaps 0 is noise, and the minimum size stops a statistically clear but tiny wobble from blocking a change. The stamps are what turn "edited a prompt without bumping it" or "changed labels without re-running" into a red build. A gate that passes because nothing was measured is worse than no gate.
**Revisit if:** the golden set grows enough that 0.02 drops become routinely "clear" and meaningless, or a metric needs its own `min_drop`.

## D-027 · 2026-11-29 · Metric scoring and intervals: Clopper–Pearson for 0/1, bootstrap over postings, paired bootstrap for comparisons

**Context:** About 160 dev postings, and claims like "0 invented salaries" that live exactly at 0%. DESIGN §6 sets targets but not how to score edge cases (unsure fields, failed extractions, hourly pay, ranges with no place).
**Options considered:** Percentile bootstrap for everything (collapses to [0, 0] when nothing is observed, claiming certainty); Wilson; exact Clopper–Pearson. Averaging per-posting precision vs micro-averaging counts.
**Decision:** 0/1 metrics (accuracies, rates) use the exact Clopper–Pearson interval. Micro precision/recall/F1 use a percentile bootstrap over postings, with the counts re-summed in every resample. `compare` uses a paired bootstrap over shared postings. Hourly ranges use a tolerance of 5,000 / 2,080 ≈ $2.40/hr. A gold range with no location matches predicted ranges at any location. A failed extraction (`pred = None`) is wrong wherever a value was required and is otherwise counted once, in `extraction_failed_rate`, not again as an abstention. Fields marked unsure aren't scored.
**Why:** 0 failures in 100 postings still allows a true rate up to ~3.6%, and only the exact interval says so. Resampling postings, not skills or ranges, respects that one posting's items are correlated. Pairing cancels "some postings are just hard", so a real change shows up with far fewer items. The $5,000 tolerance was written for annual pay, and on hourly figures it would accept almost anything (D-018's revisit condition).
**Revisit if:** the golden set grows enough that the choice of interval stops mattering, or labelers use `unsure` so often that metrics drift toward the easy postings.

## D-026 · 2026-11-29 · ATS auto labels: pay is independent truth, remote is only a hint

**Context:** PLAN M3 says to use structured ATS pay, location and remote fields as ground truth wherever they exist. They don't all mean the same thing.
**Options considered:** Auto-label every structured field; auto-label pay only; auto-label pay plus the unambiguous remote values.
**Decision:** Pay (Ashby Salary components, Lever `salaryRange`) is an auto label, and ATS pay matching ignores location, because Ashby tier titles are levels or zones ("L5 • Senior", "Zone A"), not places. Remote is auto-labeled only for Remote and Hybrid (and not when a location string says remote); OnSite is never auto-labeled. Missing ATS pay is "unknown", never "no pay". Greenhouse gets no auto labels. `ats_remote_accuracy` is read as "follows the hint where the hint is right", not independent accuracy.
**Why:** The model never sees ATS pay (D-018), so it is an honest label for thousands of postings, not just 200. The workplace type IS shown to the model in paragraph 0, so it can't be an independent check, and employers pick OnSite for hybrid offices (33 of 141 Lever onsite postings say hybrid in the text). A wrong auto label is worse than none, because it quietly scores the model against a wrong answer.
**Revisit if:** the hand labels show ATS Remote/Hybrid disagreeing with the text often, or Ashby tier titles turn out to be places often enough to score location.

## D-025 · 2026-11-29 · Golden-set sampling: stratified on predicted track, capped per company, hash-based holdout per posting

**Context:** The real data is ~72% Ashby and ~65% `other`, with a few very large boards, so a random 200 would have a handful of Lever postings, almost no `research` and one company's boilerplate repeated (the 7AI lesson).
**Options considered:** Plain random sampling; stratify on the model's predicted track (biased by the model's own mistakes); stratify on hand labels (impossible before labeling). For the holdout: a seeded random split; a key hash per posting; a split per company.
**Decision:** Strata on predicted track: 55% AI tracks (balanced across the four), 20% `other`, 10% `unknown` or mixed, 15% uniform random. Within strata a greedy balancer spreads ATS, stage, pay_source, company and track; at most 4 postings per company. Holdout = salted sha256 of the posting key < 0.2, stratified so it mirrors dev. The real draw: 200 postings, 160 dev / 40 holdout, from 103 companies (redrawn without internships, D-033) (seed 20261129).
**Why:** Stratifying makes the rare, important cases (research, Lever, pay in text) measurable. The bias of stratifying on predictions is known: the random stratum alone gives an unbiased overall estimate. A key hash means a redraw never moves an item between splits. The risk of splitting per posting rather than per company is that one company's boilerplate can sit in both dev and holdout, so a prompt tuned on dev may look better on holdout than it should; a per-company split avoids that but makes a 40-item holdout lumpier. The cap of 4 limits the leak.
**Revisit if:** holdout results run noticeably better than dev on companies that appear in both (switch to a per-company split), or the random stratum's numbers disagree with the stratified ones.

## D-024 · 2026-11-29 · Blind labeling: never show the model's answer, ATS pay or auto labels

**Context:** Labeling 200 postings by hand is slow, and pre-filling the form with the model's extraction would make it much faster.
**Options considered:** Pre-filled (correct the model's answer: fast, but anchored on it); hybrid (pre-fill only some fields); blind (label from the text alone). I chose blind.
**Decision:** The labeling tool shows the posting text with paragraph ids and the header (company, title, locations, departments, ATS hints), never the model's extraction, ATS pay or auto labels, and doesn't link to the live posting (an Ashby page shows its pay box). Labels follow `docs/LABELING.md`, not the model's habits. The relevance view shows the run's postings in a fixed shuffle without the ranker's order or why-notes.
**Why:** A person correcting a pre-filled answer accepts most of it, so the gold drifts toward the model and the eval ends up measuring agreement with itself. Hiding ATS pay keeps the auto labels an independent second opinion on the same postings.
**Revisit if:** labeling is so slow the golden set never reaches 200; then pre-fill only fields with an independent source, never the model's answer.

## D-023 · 2026-11-29 · Golden-set text stays out of git; CI checks stamped reports and makes no API calls

**Context:** The eval needs the labeled posting text, but the text belongs to the employers (CLAUDE.md), and a CI that calls the model needs an API key and costs money on every push.
**Options considered:** Commit the text and run extraction in CI (simple and fully reproducible, but republishes postings and spends on every run); keep the text out of git and have CI check committed, stamped reports. I chose the second.
**Decision:** Committed: the manifest (ids and hashes), labels, auto labels, thresholds and reports (numbers only). Gitignored: `evals/snapshots/` (the text), `evals/cache/` (model outputs) and `evals/private/` (anything from a real profile, error-analysis dumps). `make golden-snapshot` rebuilds the snapshots from the database on a new machine. `make eval-gate` in CI reads committed files only: no network, database or API key.
**Why:** Posting text stays where it belongs, and personal data never reaches git. The stamps (D-028) make a stale report fail, so CI still enforces "re-run the eval", just without paying for it.
**Revisit if:** a posting changes before a new machine snapshots it, often enough that labels can't be reproduced (keep encrypted snapshots somewhere private), or the project gets a CI budget for real eval runs.

## D-022 · 2026-11-25 · Stage-1 score: smoothed overlap x soft track weight, day-level freshness, stable shuffle for ties

**Context:** The first live feed (one real profile with 23 of 34 skill codes, the full 4,668-posting backfill) was broken: 1,264 postings tied at a perfect overlap of 1.0, mostly ones asking for a single skill, and 671 of those were `other` (sales, ops). Ties went to the newest `first_seen`, but a bulk ingest stamps every posting within ~3 minutes in board order, so "newest" meant "company name late in the alphabet" and four companies took all 20 slots. The profile's own `tracks` played no part unless set as a hard filter.
**Options considered:** Hard-filter `other` (simple, but drops borderline roles nobody ever sees, against D-004); raise the bar to a minimum skill count (an arbitrary threshold); additive smoothing of the overlap plus a soft track multiplier (keeps everything visible, rewards more matched evidence, and uses the profile's tracks).
**Decision:** `fit_score = overlap x track_weight`. Overlap = weighted hits / (weighted posting skills + 2). Track weight 1.0 when a posting track is one of the profile's, 0.8 `unknown`, 0.6 another AI track, 0.25 `other`, and 1.0 for everything when the profile names no tracks. Ties: newer *day* first, then more skill evidence, then a fixed hash of the posting id. Hard filters can now be changed with `make profile ARGS="set-filters ..."`.
**Why:** Smoothing is a prior of "two skills we don't know you have": 1 of 1 scores 0.33, 6 of 6 scores 0.75, so evidence counts. A multiplier keeps `other` visible but demoted (D-004), and lets a strong AI-track match beat a perfect sales match. Day-level freshness keeps "newer first" meaningful once polling is incremental, without letting poll order decide. The hash spreads companies and stays deterministic. Result on the same profile: 18 companies in the top 20, all engineering.
**Revisit if:** M3/M4 feedback shows good roles below rank 20 (tune the smoothing or weights against labeled data instead of by eye), or users with no tracks get a feed dominated by `other`.

## D-021 · 2026-11-21 · Matching: permissive filters as built, a posting-normalized overlap score, and a re-rank checked in code

**Context:** D-004 set the filter rules in words. Building them raised cases it didn't cover: a `remote_policy` of `unknown` with no location match, pay in other currencies, which display value the pay filter reads, and what to do when the re-ranker's output is partly wrong.
**Options considered:** For the score: plain count of shared skills (favors postings with long skill lists); Jaccard over profile and posting skills (penalizes a profile with many extra skills); share of the posting's skills the profile has, with preferred skills weighted lower. For a bad re-rank: fail the whole run; drop the bad items and keep the rest; fall back to stage-1 order.
**Decision:** Filters (`match.passes_filters`): `unknown` passes every filter. Location passes on a case-insensitive substring match either way, or when the user is `remote_ok` and the posting is remote or its `remote_policy` is `unknown`. Pay reads `display_salary` (what the card shows), only USD ranges count (no exchange rates), hourly × 2,080, and a range passes when its *top* reaches the minimum. The score is `(|required ∩ P| + 0.5 · |preferred ∩ P|) / (|required| + 0.5 · |preferred|)`, 0 when the posting lists no skills; the top 20 by score (newer first on ties) go to the re-ranker. Its output is validated item by item: the posting must be a candidate and appear once, the `why` must be non-empty, every evidence id must be a paragraph the model was shown for that posting, and a `skills_to_learn` code outside the taxonomy is dropped on its own. If the call fails or no item survives, the run is `rerank_failed` and the feed keeps stage-1 order; candidates the model left out follow the re-ranked ones in stage-1 order.
**Why:** Every filter choice errs toward letting a posting through, for D-004's reason: a wrong exclusion is invisible and a wrong inclusion produces feedback. Normalizing by the posting makes the score read as "how much of what they ask for do I have," so a short skills list doesn't win by accident and an experienced profile isn't penalized. Dropping single bad items keeps most of a mostly-good re-rank, and a citation the model was never shown can't be grounded, so it can't stand. The stage-1 fallback means a provider outage degrades the feed's order instead of emptying it.
**Revisit if:** precision@5 in M3 shows filter leaks reaching the top 5, substring location matching produces visibly wrong matches (see the open question in `LEARNING.md`), or re-rank drops are frequent enough that the fallback is the normal path.

## D-020 · 2026-11-21 · Resume and re-rank calls are sensitive: counts in logs and traces, never text

**Context:** Profile extraction sends a resume, and the re-rank prompt contains the user's profile facts. CLAUDE.md says personal data must never land in traces or eval fixtures, but `llm_runs` and Langfuse exist precisely to keep inputs and outputs for debugging.
**Options considered:** Trace everything and scrub later (the data has already left); keep resume calls out of `llm_runs` and tracing entirely (loses their cost and failure record); log those calls with their text removed.
**Decision:** `LLMCall.sensitive = True` for `extract_profile` and `rerank`. For those calls `llm_runs.output` is NULL, spans carry no input or output attributes, and `safe_error` withholds every error except API errors, because a Pydantic validation error quotes the model's output. Token counts, cost, latency and outcome are kept. The Anthropic SDK's own OTel spans are disabled (D-015). Deleting a profile cascades to its `match_runs` and `matches`; its `llm_runs` rows survive with `profile_id` / `match_run_id` set to NULL. `forget-resume` deletes the stored text and keeps the facts.
**Why:** Cost accounting and failure rates need every call, but none of them need the text. Enforcing the rule in one place (`tracing.py` and `llm_runs.py` read the flag) means a caller can't forget it. The re-rank's useful output (`why`, `skills_to_learn`) is stored in `matches` anyway, so little is lost. Cascading the match history but keeping the cost rows means deleting a user removes what they told us and keeps only what the calls cost.
**Revisit if:** debugging a bad re-rank needs its full input; then add an opt-in for my own profile only, not a general switch.

## D-019 · 2026-11-21 · Extraction runs on the same Postgres queue as polling

**Context:** Extraction needs what polling needed: retry with backoff on API errors, no two workers on one posting, and a crash that loses nothing.
**Options considered:** A plain loop over stale postings (simplest, but a crash or outage loses the run and retries are hand-rolled); a second queue table; the existing `jobs` table with a new `kind`.
**Decision:** `jobs.kind = 'extract_posting'` with a `posting_id` column, and one active job per posting (`jobs_one_active_extract_idx`). The old per-`(kind, board)` index is split into one index per kind. `make extract` enqueues every stale posting and drains the jobs; the `posting_facts` write and the fenced `queue.complete` share one transaction.
**Why:** This is the payoff of D-001: leases, the fenced commit and equal-jitter backoff (D-008, D-010) came for free, and a rate-limit storm becomes `retrying` jobs instead of a lost run. The partial unique index makes enqueueing idempotent, the same pattern as polling. Keeping `board_id` on extraction jobs means every existing query that joins jobs to boards still works.
**Revisit if:** extraction volume needs real concurrency (several workers with provider rate limits shared between them), or extraction jobs crowd out polling.

## D-018 · 2026-11-21 · ATS pay cross-check: ATS pay is displayed, and the retry never sees it

**Context:** DESIGN §5 says to compare the model's salary with the ATS's structured pay, retry once on a disagreement, then display the ATS value. It doesn't say what "agree" means, what to do when only the ATS has pay, or how to read Ashby's tiers.
**Options considered:** For agreement: exact match; within a tolerance. For "ATS has pay, text has none": a disagreement; not a disagreement. For the retry: show the model the ATS numbers; only ask it to re-read.
**Decision:** `validate.decide_pay` displays the ATS ranges whenever the ATS publishes pay (`pay_source = ats`). They agree when every ATS range has a model range in the same currency within $5,000 on both min and max (DESIGN §6's salary tolerance); extra model ranges are fine and locations aren't compared. ATS pay with no text ranges is **not** a disagreement. Ashby: only `Salary` components with a yearly or hourly interval count (no equity, bonus or commission, no monthly pay), and the tier's `title` is used as the range's location ("" when empty). Ashby's empty compensation object for hidden pay becomes None. The disagreement retry asks the model to re-read its cited paragraph and never shows the ATS numbers.
**Why:** The ATS value is structured data the employer typed in, so it can't be misread, which makes it the right thing to show. Calling "ATS only" a disagreement would spend the retry asking the model to find a salary that isn't in the text, which is pressure to invent one, the error DESIGN §6 cares most about. Keeping the ATS numbers out of the retry keeps them an independent label: if the model saw them it would copy them, and M3 could no longer use ATS pay to score salary extraction. Summing bonus or equity into a range would produce a number the employer never wrote.
**Revisit if:** M3 shows the $5,000 tolerance is wrong for hourly ranges (it makes almost any two hourly ranges agree) or Ashby tier titles are rarely places, so the pay filter almost always falls back to the highest range.

## D-017 · 2026-11-21 · One retry per posting, and which failures the queue retries

**Context:** An extraction can fail in different ways: schema-invalid output, output that breaks a validation rule, a pay disagreement, a refusal, truncation at `max_tokens`, or an API error. Each needs a rule for whether to retry, and whether the failure belongs to the posting or to the job.
**Options considered:** Retry until valid (unbounded cost); one retry per failure type (up to three calls); one retry in total.
**Decision:** At most one retry per posting, so at most two calls. Schema-invalid or validation issues get a repair retry (the original prompt plus the previous output and the issue list, "fix these, keep everything else"). If the first answer is valid, a pay disagreement can use the retry instead (D-018). Refused and truncated outputs fail with no retry. The results map onto state like this:

| Result | `posting_facts` | Job |
|---|---|---|
| ok (after 1 or 2 calls) | `ok` | `done` |
| still invalid after the retry, refused, truncated | `failed` with `issues` | `done`: deterministic, not retried by the queue |
| retryable `api_error` (429, 5xx, connection, after the SDK's 2 retries) | no row change | `retrying` with backoff |
| non-retryable `api_error` (400, 401, unknown model) | no row change | `dead` |
| lease lost | rolled back | the other worker's run counts |

Every call's `llm_runs` row is written outside the state transaction (D-009), in all of these cases.
**Why:** One retry bounds the worst case at about twice the median cost per posting, so the backfill cost is predictable. A posting still wrong after a targeted repair is usually wrong for a reason a third call won't fix (an odd posting or a weak prompt), and its `failed` row with issues is exactly what M3 error analysis wants to read. Refusals and truncation would repeat on the same input. An outage says nothing about the posting, so it mustn't mark it failed; the queue retries it once the API recovers.
**Revisit if:** the repair retry rarely fixes anything (then it's wasted money), truncation shows up (raise `max_tokens` in a new prompt version), or failed rows pile up for one issue type.

## D-016 · 2026-11-21 · The posting header is paragraph 0: citable for most fields, never for numbers

**Context:** Locations, remote policy and often seniority are stated only by the job board (title, ATS location and department fields, Ashby's workplace type), not in the description. Every field needs a paragraph citation (D-011), so without an id for that information the model can't cite it and validation rejects honest answers.
**Options considered:** Exempt those fields from citations (weakens grounding); store the header as a real paragraph in `postings.paragraphs` (changes what the content hash covers); render it as a derived paragraph 0 on every call.
**Decision:** `render.header_paragraph` builds `[0]` from the company, title, ATS locations (sorted, as in the hash), departments and ATS hints. It is shown to the model and passed to `validate_facts`, but not stored. It may be cited for track, seniority, locations and remote policy, but never for `salary` or `years_min`, which must cite the description paragraph where the number appears (enforced in `validate.py`). ATS compensation is never a hint.
**Why:** Paragraph 0 keeps every field citable without exempting any, and validation sees exactly what the model saw. Numbers are excluded because a header's digits ("5 openings", a street address) would let an invented salary pass the numbers-in-text check. The accepted cost: departments and ATS hints are in the prompt but not in `content_hash`, so a change to only those leaves the facts looking fresh. The title and locations, which matter most, are hashed.
**Revisit if:** M3 error analysis finds facts that are wrong because a department or workplace-type change didn't trigger re-extraction.

## D-015 · 2026-11-21 · Providers call `create` and validate in our code, and never raise

**Context:** Both SDKs have structured-output helpers (`messages.parse` for Anthropic, `responses.parse` for OpenAI) that return a parsed Pydantic object. Reading their source showed they raise on output that doesn't fit the schema, including a response truncated at `max_tokens`, and the exception carries neither the raw text nor the token usage.
**Options considered:** Use the parse helpers and catch the exception (loses the text and the cost of a call we paid for); call `create` with the schema and validate ourselves.
**Decision:** Providers call `messages.create` / `responses.create` with the schema built by the SDK's own converter (`anthropic.transform_schema`, OpenAI's `type_to_response_format_param`), so the request is identical to what `parse` sends, then validate with Pydantic in our code. `Provider.complete` never raises: every call returns an `LLMResult` with outcome `ok`, `invalid` (text came back but failed the schema; `raw_text` kept), `refused`, `truncated` or `api_error` (with `retryable`). The SDKs' own retries (2) handle 429s and 5xx; there is no second retry layer. The Anthropic SDK's built-in OpenTelemetry is turned off (`open_telemetry=False`).
**Why:** The repair retry needs the invalid text to show the model what it got wrong, and cost accounting needs the usage of every call, including the failed ones. A closed set of outcomes means callers handle failures with a `match` on a value instead of guessing which exceptions an SDK throws. SDK spans would duplicate every generation in Langfuse next to ours, and they could carry prompt content, which would break the resume rule (D-020).
**Revisit if:** an SDK release makes the parse helpers return text and usage on failure, or we need streaming.

## D-014 · 2026-11-21 · Model tiering: Haiku for extraction, a stronger OpenAI model for re-rank, set in the prompt file

**Context:** Extraction runs on every posting (4,668 today, plus every edit), while the re-rank runs on 20 candidates per user per run. PLAN M2 asks for a cheap model for volume and a stronger one for the few re-ranked results, and DESIGN sets budgets of ≤ $0.01 per posting and ≤ $0.05 per user per week.
**Options considered:** One model for everything (simpler, but either expensive at volume or weak at ranking); a small model for extraction and a stronger one for re-rank; the model chosen in code or config, or in the prompt file.
**Decision:** Extraction and profile extraction use Anthropic `claude-haiku-5-5` ($0.10 in / $0.50 out per MTok, cache read $0.01) with effort `low`. The system prompt (instructions plus the taxonomy, about 2.2K tokens) is marked cacheable, so every call after the first reads it at a tenth of the price; the backfill of 4,668 postings is estimated at $3–5. Re-rank uses OpenAI `gpt-6.2-sol` ($2 in / $10 out per MTok), which was my choice so both providers are used for real. Provider, model, `max_tokens` and effort live in each prompt's frontmatter, so changing a model is a prompt version bump and re-extracts everything.
**Why:** Extraction is mostly careful reading against a fixed schema, which a small model can do when code checks every answer. Ranking and writing a grounded "why" is the judgment call, and it runs on 20 items, so a stronger model costs little in total. Putting the model in the prompt file means `llm_runs` and `posting_facts` always know exactly which prompt *and* model produced a row, and M3's "a prompt or model change must pass the evals" rule covers both. **Open:** the re-rank estimate is about $0.08–0.10 per user per run, above DESIGN's ≤ $0.05 per week. That is unmeasured until the first live run, and fixes (a smaller re-rank input, a cheaper model, fewer candidates) wait for real numbers. Whether the system prompt is long enough to be cached at all is also unconfirmed until `cache_read_tokens` shows up in `llm_runs`.
**Revisit if:** measured extraction cost exceeds $0.01 per posting, the re-rank stays over budget, or M3 shows Haiku's field accuracy below target.

## D-013 · 2026-11-21 · Poller runs hourly; a board is due 6 hours after its last successful poll

**Context:** The plan says to poll every 6 hours. A cron job that runs exactly every 6 hours drifts against `last_polled_at` (a board polled at 00:00:30 isn't "6 hours old" at 06:00), and a laptop that sleeps through one run waits another 6 hours.
**Options considered:** Cron every 6 hours with a "due after 5.5 hours" slack; cron hourly with "due after 6 hours"; a long-running scheduler process.
**Decision:** Cron runs `make ingest` hourly. The poller enqueues only enabled boards whose `last_polled_at` is null or more than 6 hours old (`poller.POLL_INTERVAL`).
**Why:** Running more often than the interval costs nothing, because boards that aren't due are skipped and enqueueing is idempotent. A missed run is caught up within an hour. Real spacing ends up between 6 and 7 hours, which is within the design's ≤ 8-hour freshness target. A failing board keeps its old `last_polled_at`, so it stays due and is retried once its previous job is dead.
**Revisit if:** we deploy to a host with a real scheduler in M5, or freshness needs to be tighter than 7 hours.

## D-012 · 2026-11-21 · Raw responses are deduplicated by hash, which also makes them the cache

**Context:** R6 says to cache raw responses, and D-009 says to log every fetch. One full set of distinct bodies for 165 boards is about 28 MB (measured), and most boards don't change between polls.
**Options considered:** Store every body (simple, but about 28 MB per run, more than 100 MB a day hourly); store nothing on success (loses the evidence D-009 exists for); store a body only when it differs from the board's last stored body.
**Decision:** Every fetch gets a `raw_fetches` row. The body is hashed as canonical JSON (sorted keys, no whitespace); if the hash equals the board's latest stored body's hash, only `body_sha256` is stored and `body` stays NULL.
**Why:** Every poll stays on record (status, error, and which content it saw) for the cost of a hash when nothing changed. Canonical JSON means a reordered key isn't a "new" body. The unchanged rerun on 2026-11-21 stored 165 hashes and 0 bodies.
**Revisit if:** some boards return volatile fields (timestamps in every response) so the hash never matches; then hash only the parts we parse.

## D-011 · 2026-11-21 · How descriptions become numbered paragraphs

**Context:** M2 has the LLM cite paragraph IDs, and code checks those citations (for example, a salary number must appear in the cited paragraph). The cleaner's choices decide how precise and how checkable a citation can be.
**Options considered:** Split on blank lines in a text dump (loses list structure); one paragraph per block element; a third-party HTML library such as BeautifulSoup or selectolax.
**Decision:** Stdlib `HTMLParser`. Each block element is a paragraph, and so is each `<li>` (prefixed with `- `) and each table row (cells joined with ` | `). A single `<br>` also ends a paragraph. IDs are 1-based positions. Text is unescaped and whitespace collapsed, and characters are never reworded, so `$180,000 – $220,000` keeps its en dash. Zero-width characters are removed. `content_hash` is sha256 over a JSON list of the whitespace-normalized title, the **sorted** locations and the cleaned text. `CLEANER_VERSION` is stored next to the hash, not inside it.
**Why:** Smaller paragraphs make citations precise: "the salary is in paragraph 14" beats "somewhere in this 400-word block." Many postings use `<br>` instead of `<p>`, so treating it as a break avoids giant paragraphs. Sorting locations stops an ATS reordering them from looking like an edit. Keeping the version out of the hash means a cleaner bump only marks the postings whose text actually changed as edited, so M2 doesn't pay to re-extract identical input. No new dependency is needed for ATS fragment HTML.
**Revisit if:** M2 citations often need two adjacent paragraphs (splitting too fine), or `<pre>` and code blocks turn out to matter (whitespace is collapsed today). The M2 prompt must show locations in the same sorted order the hash uses.

## D-010 · 2026-11-21 · Queue retry policy: equal-jitter backoff, Retry-After honored, dead on reclaim

**Context:** D-008 defined leases and the fenced commit. Still open: how long to wait between attempts, what to do with a server's `Retry-After`, and what happens to a job whose lease expired on its last attempt.
**Options considered:** Fixed delay; exponential delay with no jitter (boards that failed together retry together); exponential delay with full jitter (can retry almost immediately); exponential delay with equal jitter.
**Decision:** The delay is `60 s × 2^(attempts−1)`, capped at 1 hour, with equal jitter (half fixed, half random). A `Retry-After` in seconds sets a floor, itself capped at 6 hours. `max_attempts = 5`, and a 4xx other than 429 goes straight to `dead`. An expired `running` job that has no attempts left is marked `dead` by the claim instead of being run again. The fence token is `(locked_by, attempts)`.
**Why:** Equal jitter spreads retries out but keeps a floor, so we never hammer a server that just failed. The server knows its own rate limit better than we do, so its `Retry-After` wins, but a bogus value can't park a job for a year. Burying at claim time is what turns "the worker crashes on this board every time" into a visible `dead` row instead of an endless loop. Including `attempts` in the fence means even the same worker, reclaiming its own expired job, can't commit with the stale claim.
**Revisit if:** dead jobs show up for boards that recover on their own (raise `max_attempts`), or M5's provider retries need different numbers; they get their own constants.

## D-009 · 2026-11-17 · Evidence logs are written outside the state transaction

**Context:** Every board fetch is saved to `raw_fetches` (R6). D-008 puts the postings writes and "mark job done" in one transaction that rolls back on any failure. The question is whether the raw fetch belongs inside that transaction.
**Options considered:** Inside (atomic with the postings, but a crash during processing rolls the response away, and failed fetches never reach that transaction at all); before it, in its own committed transaction (every fetch is recorded, at the cost of an extra commit and occasional rows with no matching postings writes).
**Decision:** The worker writes the `raw_fetches` row right after the fetch, for every outcome (ok, retryable, permanent), and commits it before parsing and the state transaction begin.
**Why:** `raw_fetches` is a log of what the server said, and it matters most when something went wrong: reproducing a parser crash, or checking whether a posting that closed was really missing. A log inside the state transaction gets erased by exactly the failures it exists to explain. Atomic transactions are for state that must stay consistent; append-only evidence is written immediately and independently. The same rule applies to `llm_runs` in M2.
**Revisit if:** raw fetch storage grows faster than retention can trim it.

## D-008 · 2026-11-17 · Queue jobs hold a lease, and the commit is fenced on it

**Context:** A worker claims a job, sets it to `running`, then gets killed (OOM, deploy, Ctrl-C). Nothing ever moves that row out of `running`, so the board silently stops being polled.
**Options considered:** Hold one transaction open across claim, fetch and write (Postgres rolls back on crash, but holds a connection and lock during network I/O and hides the `running` state); a separate reaper process that resets stuck jobs (one more thing to run); a lease checked by the claim query itself.
**Decision:** Claiming sets `locked_by`, `locked_at` and `lease_expires_at` (about 10 minutes) and increments `attempts`. The claim query treats a `running` job with an expired lease as claimable. The final "mark done" step in the per-board transaction only succeeds if this worker still holds the lease; otherwise the whole transaction rolls back.
**Why:** The next worker looking for work rescues stuck jobs, so nothing extra has to run. The lease is many times longer than a real board run (seconds), because a lease that is too short lets two workers process the same board; upserts survive that, but `missed_polls` would be counted twice and postings would close early. Fencing the commit stops a slow worker from writing stale results over a newer run. Counting attempts at claim time means a board that crashes the worker every time ends up `dead` instead of looping forever.
**Revisit if:** real board runs approach the lease length, or `dead` jobs show up with no `last_error` (crashes we never see).

## D-007 · 2026-11-17 · A posting closes after 3 consecutive missed polls

**Context:** "Closed" is the only state inferred from absence: a posting just stops appearing. A timeout, a 429 or a glitchy empty response can look like every posting vanished.
**Options considered:** Close as soon as a posting is missing (fast, but one bad response closes a whole board); close when the drop is under a percentage threshold (fires constantly on small boards, where one closure is 11%); close after N consecutive misses in successful polls.
**Decision:** A posting closes after missing 3 consecutive successful polls, tracked by a `missed_polls` counter that resets whenever it is seen. Failed fetches (timeouts, 429s after retries) don't count as polls. An empty `{"jobs": []}` response does count, but the first time a non-empty board comes back empty, I get an alert. A posting that reappears goes back to `open` with `reopened_at` set; `first_seen` never changes.
**Why:** The two errors aren't equal. Closing an open posting is invisible: a real job disappears from feeds and nobody notices. Keeping a closed posting one poll too long costs about 6 hours of staleness, and the user sees "position filled" if they click. So I accept 12–18 hours of delay to make one-off glitches harmless. An empty board still counts so a company that freezes hiring or moves ATS eventually closes; the alert gives me 12 hours to check before it does.
**Revisit if:** postings often reopen right after closing (N is too small), or users complain about stale postings (N is too large).

## D-006 · 2026-11-17 · Content hash covers only what the LLM reads

**Context:** Change detection needs to tell "edited" from "unchanged". Every edit triggers re-extraction in M2, so a false edit costs money.
**Options considered:** Hash the full raw JSON (simple, but Greenhouse compliance flags, new API fields or key order would mark every posting edited at once); trust the ATS's `updated_at` (its triggers aren't documented); hash a chosen set of cleaned fields.
**Decision:** The hash covers the cleaned title, locations and description text. Departments, offices, timestamps and compliance fields are stored (in `ats_raw`) but not hashed. A `cleaner_version` is stored next to the hash. Postings keep only the current text; golden-set and feedback records snapshot the text or its hash when they are made.
**Why:** "Edited" should mean "the extraction might come out differently", so the hash covers exactly the extraction's inputs: hash what feeds the model, store what feeds the UI. Hashing cleaned text means escaping changes or stray whitespace aren't edits. The catch is that changing the cleaner changes every hash, which is why the version is stored. Snapshotting only labels and feedback, rather than versioning every posting, protects the evals (labels can't drift when an employer edits a posting) without adding a version join to every query.
**Revisit if:** extractions differ between postings with the same hash (a field that matters isn't hashed), or I want the history of how postings changed over time.

## D-005 · 2026-11-17 · Posting identity is (ats, board_token, external_id)

**Context:** Reruns of the poller must create zero duplicates (M1 gate), including when two pollers run at the same moment.
**Options considered:** `external_id` alone (an ID is only unique within the system that issued it); `(board_token, external_id)` (works today only because no two ATSs in the seed list share a token); `(ats, board_token, external_id)`.
**Decision:** `(ats, board_token, external_id)`, enforced as a database unique constraint (stored as `(board_id, external_id)`, where `board_id` stands for one `(ats, board_token)`). Writes use `INSERT … ON CONFLICT DO UPDATE`. A company that moves to a different ATS gets new postings, and the old ones close.
**Why:** Each ATS names its boards independently, so the key has to include the system that issued the ID. A check in Python can't prevent duplicates: two pollers can both see "doesn't exist" and both insert. The constraint makes the database the referee, and `ON CONFLICT` turns the conflict into the normal update path, since after the first poll almost every write hits an existing row. Linking postings across an ATS move isn't worth the complexity for how rarely it happens.
**Revisit if:** companies switching ATS turns out to be common enough to break history on the market page.

## D-004 · 2026-11-11 · Permissive filters, strict ranking

**Context:** Matching applies hard filters (track, seniority, location, pay) in code, but most of the filtered fields come from LLM extraction and can be `unknown` or wrong. Postings with several salary ranges, and users with several acceptable locations, also need a rule for the pay filter.
**Options considered:** Strict filters (drop anything `unknown` or borderline: high precision, but misses that nobody ever sees); permissive filters with strict ranking (let borderline postings through and rely on the re-ranker and precision@5 to keep them out of the top 5).
**Decision:** Permissive filters, strict ranking. A field extracted as `unknown` passes its filter. The pay filter compares the user's minimum against the range for the user's location; if no range matches, it uses the highest range. With several user locations, the posting passes if *any* matching range meets the minimum. Hourly ranges are annualized at 2,080 hours; OTE is compared against the minimum as is. A posting passes the track filter if any of its tracks matches; `unknown` passes, `other` does not.
**Why:** A posting that is wrongly filtered out is a miss nobody ever sees, so no metric or feedback catches it. A borderline posting that gets through is visible: the user can mark it "not relevant," and that becomes eval data. Precision, which §6 of the design doc says matters more, is enforced at the ranking stage instead of the filter. The highest-range fallback follows the same rule. When no range matches the user's location, the pay that applies to them is unknown, and the highest published range is the most it could plausibly be. Filtering on it therefore drops only postings that miss the minimum under every published range; the lowest range would also drop postings that might qualify, and nobody would see those misses. The cost is some matches whose real pay is below the minimum. That cost is visible: the card shows every range with its location, so the user sees the real numbers before clicking and can mark the match "not relevant."
**Revisit if:** precision@5 misses its target because borderline postings reach the top 5, the model's `unknown` rate climbs (abstaining becomes a way to slip past the filters), or remote users often mark highest-range-fallback matches "not relevant." In that last case, switch the fallback to the lowest range.

## D-003 · 2026-11-11 · Salary as a list of location-linked ranges

**Context:** Many Series B/C postings publish several pay ranges by location (e.g. SF, NYC, remote), and some give OTE or hourly pay. A single `salary_min`/`salary_max` pair can't represent them.
**Options considered:** A single range (simple, but wrong for every city except one); a primary range chosen by the model or by code (still one number, and "primary" is a judgment call that's hard to label); all ranges, each linked to a location (more schema and more scoring decisions, but faithful to the posting).
**Decision:** `salary_ranges` is a list of {`location`, `min`, `max`, `currency`, `pay_type`}. Each `location` must appear in the posting's `locations`, and one paragraph citation covers the whole list.
**Why:** Pay is the field users check first, so showing a range that doesn't apply to them is a trust-breaking error. Keeping every range avoids picking the wrong one. Linking each range to a normalized location lets code check the extraction (the location must exist in `locations`) and lets the pay filter use the range that applies to the user (see D-004). The cost is that scoring gets harder; we score each range separately and count missing and extra ranges, so one wrong city can't hide behind a right one.
**Revisit if:** ranges often span several paragraphs (the single citation breaks the numbers-in-text check), or location normalization proves unreliable enough that ranges can't be matched to users.


## D-002 · 2026-11-11 · No agent framework in this project

**Context:** LLM calls need structured outputs, retries and tracing.
**Options considered:** LangChain or LangGraph (batteries included, more abstraction); raw provider SDKs (more code, full visibility).
**Decision:** Raw Anthropic and OpenAI SDKs.
**Why:** This project has no multi-step agent, so a framework adds abstraction without much payoff. Calling the APIs directly teaches what frameworks hide (schemas, retries, token accounting) and makes provider fallback something I build rather than configure. LangGraph is saved for Project 2, where an agent loop justifies it.
**Revisit if:** the matching step grows into a multi-step agent.

## D-001 · 2026-11-11 · Postgres as the job queue

**Context:** Ingestion needs a queue for per-board fetch jobs, with retries and backoff.
**Options considered:** Redis + a queue library (fast, extra service); a managed queue such as SQS (durable, extra cloud setup); Postgres with `SELECT … FOR UPDATE SKIP LOCKED` (no new service, transactional with the data).
**Decision:** Postgres with `SKIP LOCKED`.
**Why:** Volume is small (hundreds of boards, a few runs a day), so throughput isn't the constraint. Keeping jobs in the same database as the data means enqueueing and writing results can share a transaction. Building the claim logic by hand is also a learning goal for M1.
**Revisit if:** job volume grows past what a single Postgres instance handles comfortably, or long-running jobs start holding locks.

<!-- New decisions go above D-001, newest first -->
