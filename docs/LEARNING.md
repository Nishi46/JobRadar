# Learning Log

One entry per work session, newest first. Claude appends an entry when you say "wrap up" (see CLAUDE.md). Edit it so it's in your words: this log is your interview-prep material.

**Format**

```
## YYYY-MM-DD · M# · <one-line summary>

**Built:** what exists now that didn't before
**Learned:** concepts, in plain language, as if explaining to an interviewer
**Mistakes:** what went wrong and what it taught me
**Predictions vs. reality:** what I expected a test/eval/prompt to do, and what happened
**Open questions:** things to look up or ask next time
**Interview story candidate?** yes / no — if yes, one sentence on the story
```

---

<!-- Entries go below this line, newest first -->

## 2026-12-14 · M4 · Product built by parallel agents, end-to-end run, learn notes moved to OpenAI and stopped preaching

**Built:** Two rounds of M4 by parallel agents (Delegate, at my request):
- magic-link sign-in with sessions (D-059 area);
- resume upload into the profile;
- web pages: feed, profile, posting, market, sign-in;
- feedback buttons;
- the "what would I need to learn" streamed note (D-060);
- the email digest with unsubscribe links (migrations 0008–0010).

Then a real end-to-end run against both servers. `learn_gaps` v2 moved the note to OpenAI `gpt-6.2-sol`, and v3 skips soft skills.
**Learned:**
- *Unit tests share the author's assumptions.* The learn proxy's same-origin check compared against `request.url`, the server's own idea of its address. The tests built the request URL and the Origin from the same host, so they couldn't fail. The first real request (browser on 127.0.0.1, server calling itself localhost) got a 403. The fix compares against the host the browser addressed (`X-Forwarded-Host`, else `Host`). A deploy proxy would have hit the same bug.
- *Failure paths are worth checking for real too.* The Anthropic account ran out of credits mid-run. The note route returned a clean 502, logged an `api_error` row at $0, and cached nothing, as designed.
- *A Claude subscription doesn't pay for API calls.* The app's key bills Console credits. Claude Code usage is separate and can't be routed into my own app.
- *Name the categories in the prompt instead of asking the model to judge them.* v3 lists the codes to skip (COMMS, OWN, PRODUCT) rather than saying "soft skills". The open alternative is to drop them in code, which is deterministic.
- *Zero failures in a small sample proves little.* 0 leaks in 5 notes still allows a leak rate up to about 45% (95% upper bound). It shows leaks aren't common, not that they're rare.
- *Cache keys make prompt changes safe.* Notes are keyed by prompt version, so v2 and v3 never serve each other's notes.
**Mistakes:**
- Two tests hardcoded the provider (`"anthropic"`) when they meant "the provider the prompt names", so a config change broke them. They now read it from the prompt.
- My leak check (case-insensitive `OWN`) matched "your own workflow". Read the hits before counting them.
- In the first prompt-iteration pick I nearly forgot the holdout rule. The fix was to exclude all 200 golden-set postings before sampling.
**Predictions vs. reality:**
- Learn call passes and the second call is a cache hit: right ($0.0058; the hit took 24 ms).
- v3 skips all three soft skills and leads with MCP and TypeScript: right ($0.0054).
- 0 of 5 leak, and the Recruiting Coordinator note says "no technical gaps": right ($0.021).
**Open questions:**
- Should soft skills be dropped in code rather than by a prompt rule?
- Should a software engineer's feed ever show a Recruiting Coordinator posting? That's a matching problem, not a learn-note one.
- A learn-note eval (leaks, citation faithfulness) before trusting any more prompt changes?
- Go back to Haiku (about 12x cheaper) once there are credits?
- Still unproven: the Anthropic stream, and the sign-in buttons in a real browser.
**Interview story candidate?** yes: the Origin bug. Tests that build input and expectation from the same assumption can't catch a wrong assumption, and only a run in the real topology found it.

## 2026-12-14 · M3 · Hourly ingest runs, $0.59 catch-up extraction, planted negatives for the judge

**Built:** Fixed the launchd agent, which still pointed at the old repo path; hourly ingest now runs. Removed the dead `liberate` board; it's disabled, not deleted. Added `make extract NEW=1` (D-051): it extracted the 695 never-extracted postings for $0.59 instead of re-extracting all 5,363 for about $4.60. Added `make plant` (D-052): gpt-6.2-sol changes one claim about the job in a real why-note, and the plant is mixed blind into the label queue in place of its original. Ran match runs 111/112, planted 12 notes, had a Claude subagent label all 40 notes, judged them with judge_why v2, and added LABELING J5 for "research" claims (D-053). Session spend about $0.79.
**Learned:**
- *The cheapest model isn't the biggest saving; not doing the work is.* Haiku was already the cheapest model. Skipping postings that already had facts cut the cost 8x. The price is mixed v1/v5 facts, which D-051 records.
- *Negatives make kappa meaningful.* With 3 unfaithful notes in 60, one flip moved kappa by 0.2–0.4. Plants supply negatives cheaply. But one clean edit is easier to catch than a real mistake, so report kappa on real notes separately: 0.946 on all 40 vs 0.781 [0.000, 1.000] on the 28 real ones.
- *Plants need to be built so they're guaranteed one edit.* The model returns a span and a replacement, and code applies it only when the span occurs exactly once. Showing a plant next to its original would give it away, so the label queue swaps them.
- *Fresh runs aren't automatically fresh data.* Unchanged profiles brought back 31 of the 40 postings from the earlier calibration set.
- *Writing a general rule beats ruling on one note.* J5 changed only 112:3222, but now every "research" claim is judged the same way.
**Mistakes:**
- I chose subagent labels over my own blind ones. That's fast, but it repeats D-050's self-agreement problem, so the judge still can't gate anything.
- J5 was written after seeing the judge's reason, so it's fitted toward the judge, like J1–J4.
**Predictions vs. reality:**
| | Predicted | Got |
|---|---|---|
| Kappa | 0.7 | 0.890 [0.717, 1.000]; 0.946 after J5 |
| Plants caught by the judge | 10 of 12 | 12 of 12 |
| Interval below 0.6 | yes | no |
I underestimated how easy clean planted edits are to catch.
**Open questions:**
- The judge's one remaining error (112:1942) treats a fit statement as a job claim, which the prompt already forbids. Is that noise, or a pattern worth a v3?
- How many real negatives does the real-notes interval need before it means anything?
- When do the v1-extracted postings need re-extracting?
**Interview story candidate?** yes: planting negatives to calibrate an LLM judge, and why kappa on the plants alone overstates trust.

## 2026-11-29 · M3 · Eval harness: code complete, golden set drawn, no labels yet

**Mode:** Delegate (I asked for it; parallel agents built against one written spec: sampling + auto labels, labeling tool + `LABELING.md`, metrics + bootstrap, runner + gate + error analysis, matching eval + judge). CLAUDE.md lists all of M3's metrics, calibration, intervals, thresholds and error analysis as Teach areas, so the walkthrough below is not optional.
**Built:** The golden set: 200 postings (160 dev / 40 holdout) from 103 companies (redrawn without internships, D-033), ids and hashes committed, text gitignored. ATS auto labels for pay and remote. A blind Streamlit labeling tool with three modes (postings, relevance, judge labels). Field-level metrics with confidence intervals. An eval runner that reuses the production extraction code and caches outputs. A CI gate that checks committed reports without any API call. Error analysis. A ranking eval (NDCG@10, precision@5) and an LLM judge with a kappa calibration. Migration 0004 and a separate test database. `make golden-sample`, `golden-snapshot`, `label`, `eval`, `eval-holdout`, `eval-gate`, `error-analysis`, `eval-match`, `judge`, `judge-calibrate`. Decisions D-023 to D-032.
**Results:** 818 tests pass, ruff and mypy strict are clean. **No metric has a value yet**, because nothing is labeled.
**Learned:**
- *Label blind.* If the labeling form shows the model's answer, I'd accept most of it and the eval would measure the model agreeing with itself (D-024).
- *An auto label is only ground truth if the model never saw it.* ATS pay is hidden from the model, so it is an independent check on thousands of postings. ATS remote is shown to the model as a hint, so it only measures hint-following (D-026).
- *Intervals at 0%.* The bootstrap says [0, 0] when nothing failed, which claims certainty. The exact Clopper–Pearson interval says 0 out of 100 still allows up to ~3.6% (D-027).
- *Resample postings, not skills.* One posting's skills are correlated; treating them as independent makes intervals look narrower than they are.
- *Paired comparisons.* Comparing two prompts on the same postings cancels "some postings are just hard", so a real change shows up with far fewer items. A change whose interval overlaps 0 is not an improvement.
- *CI can check that an eval was run without running it.* The report is stamped with the sha256 of the prompt, manifest and labels; if any of them changes, the gate fails until `make eval` is re-run (D-023, D-028).
- *Stratify, but keep a random stratum.* Stratifying on the model's predicted track makes rare cases measurable but is biased by the model's own mistakes; the random 15% gives an unbiased overall number (D-025).
- *A judge is just one more model until it is calibrated.* It gates nothing until its kappa against my own labels is ≥ 0.6 (D-031).
**Teach areas that were delegated:** walk through `evals/metrics.py`, `evals/bootstrap.py`, `evals/report.py` and `evals/thresholds.toml` myself ("explain", "quiz me"), and rewrite the D-025 to D-028 "Why" lines in my own words where I disagree. `default_min_drop = 0.02` (D-028) and the LABELING.md questions were decided on 2026-11-29 (D-033) before labeling.
**Mistakes:** _(fill in)_
**Predictions vs. reality:** _(fill in before the first `make eval`: which metric will miss its DESIGN §6 target, how wide will the seniority interval be with 160 postings, and how many invented salaries? Then compare.)_
**Open questions:**
- The holdout is split per posting, so one company's boilerplate can be in both splits. Is that leak big enough to need a per-company split (D-025)?
- Is 0.02 the right minimum regression size once real intervals exist?
**Interview story candidate?** yes: the CI gate enforces "every prompt change was evaluated" with stamped reports, without ever calling a model or committing the employers' text.

## 2026-11-21 · M2 · Extraction, validation, providers, tracing, profiles and matching: code complete

**Mode:** Delegate (six parallel agents building against one written contract: schema + validation, providers, migration + queue + `llm_runs` + tracing, prompts + rendering, profiles + matching, the extraction pipeline).
**Built:** Migration 0003 (`posting_facts`, `llm_runs`, `profiles`, `match_runs`, `matches`, and `extract_posting` jobs on the same queue). The `PostingFacts` schema and the 34-code taxonomy. `validate.py` (citations, taxonomy, salary numbers in the cited text, ATS pay normalization, `decide_pay`). Anthropic and OpenAI providers with a closed set of outcomes and per-call cost. Versioned prompt files with the model in the frontmatter (`extract_posting.v1`, `extract_profile.v1`, `rerank.v1`). OpenTelemetry spans for Langfuse. The extraction pipeline and worker (one bounded retry, fenced commit). Profiles from a resume, and two-stage matching. `make extract`, `make profile`, `make match`, `make cost`. Decisions D-014 to D-021.
**Results:** 548 tests pass with every provider faked, and ruff and mypy strict are clean. **Nothing has run against a real API yet** (no keys in `.env`), so there are no real numbers on cost, failure rate or quality.
**Learned:**
- *Structured outputs are a request, not a guarantee, so validate in code.* The schema constrains the JSON's shape, but only code can check that paragraph 14 exists, that "180000" appears in it, and that `EVALS` is in the taxonomy. Code checks every posting for free; an eval only samples.
- *Grounding by citation that code checks.* The model cites paragraph ids, never free-text quotes, so a check can look up the paragraph and confirm the number is there. This makes an invented salary impossible to store, not just unlikely. The header is paragraph 0 so ATS-only facts (locations, remote) are citable, but numbers can't cite it (D-016).
- *Why the SDK's parse helpers were bypassed.* `messages.parse` and `responses.parse` raise on bad or truncated output and lose both the text and the token usage. The repair retry needs the text, and cost accounting needs the usage of calls that failed. So we call `create` with the SDK's own schema converter and validate ourselves (D-015).
- *Model tiering.* A small model reads thousands of postings against a fixed schema; a stronger model ranks 20 per user and writes the "why." Putting the model in the prompt file makes a model change a version bump, so the eval gate covers it (D-014).
- *One bounded repair retry.* Show the model its previous answer and the list of problems, once. That caps the worst case at two calls per posting. A posting still wrong after that is a `failed` row with its issues, which is error-analysis data for M3 (D-017).
- *Cost accounting per call from day one.* Every call, including refused and failed ones, gets an `llm_runs` row with tokens, cost and latency, committed outside the state transaction (D-009), so a rollback can't erase what we paid for.
- *Keep ATS pay an independent label.* Users see the ATS pay when it exists, but the model never sees it, not even in the disagreement retry. If it did, it would copy the numbers and M3 couldn't use ATS pay to score salary extraction. "ATS has pay, text has none" isn't a disagreement, because the retry would pressure the model to invent a salary (D-018).
- *Personal data in traces.* Resume and re-rank calls are flagged `sensitive`: no text in `llm_runs.output` or spans, and errors are redacted because a validation error quotes the output. The SDK's built-in OTel is turned off so it can't leak content around our rule (D-020).
**Teach areas that were delegated:** CLAUDE.md lists the `PostingFacts` schema, validation rules, the extraction prompt, retry logic and cost accounting as Teach areas for M2, and all of them were written by agents. Before M3, walk through `pipeline/src/jobradar/extract.py`, `pipeline/src/jobradar/validate.py` and `prompts/extract_posting.v1.md` yourself (say "quiz me" or "explain"), and rewrite the D-014 to D-021 "Why" lines in your own words where you disagree.
**Mistakes:** _(fill in: what would you have designed differently if you'd written the schema, prompt and validator yourself?)_
**Predictions vs. reality:** _(fill in before the first `make extract LIMIT=25`: what share will be `ok`, which issue field will fail most, what cost per posting, and will `cache_read_tokens` be non-zero? Then compare.)_
**Open questions:**
- **Labeling rules made in the prompt that you must confirm**, because the M3 golden-set labels have to follow the same rules or the evals measure a disagreement about rules, not extraction quality: a span of levels ("Senior/Staff") takes the lowest; with no stated level, years decide it (under 2 junior, 2–4 mid, 5–7 senior, 8+ staff_plus); one-sided pay ("up to $250K") is skipped; "must be authorized to work in the US" on its own is `unstated` visa; track `other` means any role that isn't AI engineering, including engineering that doesn't build AI systems.
- Location matching is a case-insensitive substring match, so a user location "US" matches "Austin, TX" (the "us" in "Austin"), and "CA" matches "Canada" and "Chicago". Short or region-level user locations need real normalization, or exact matching on the normalized values.
- The $5,000 pay tolerance is in dollars, so every hourly range agrees with every other within $5K/hr. Hourly needs its own tolerance.
- Ashby monthly pay (and bonus, equity) is dropped from the ATS ranges. How common is it on these boards?
- A salary listed across several paragraphs (one range per city, each in its own `<li>`) fails the single-citation check (D-003's revisit condition). How many real postings do this?
- `skills_to_learn` is the posting's required skills minus the profile's skills: plain set arithmetic. Should code compute it instead of the re-rank model?
- The re-rank is estimated at $0.08–0.10 per user per run, over DESIGN's ≤ $0.05 per user per week. Measure it, then decide: fewer candidates, a smaller input, or a cheaper model.
- Each attempt is its own Langfuse trace; there's no parent span per posting tying attempt 1 and the repair retry together. Add one before M3 error analysis?
**Interview story candidate?** yes: "every salary number must appear in the paragraph the model cites" turns the worst extraction error (an invented salary) from a rate an eval estimates into something code rules out, and the ATS pay is kept away from the model so it stays an honest label.

## 2026-11-21 · M1 · Ashby and Lever clients, cleaner, queue, worker, poller: M1 done

**Mode:** Delegate (I asked Claude to write it; four parts were built in parallel by agents against one shared contract).
**Built:** `PostingInput`, the one shape every ATS adapter returns. Ashby and Lever adapters next to Greenhouse. The HTML cleaner (numbered paragraphs plus the content hash). The Postgres queue (claim with `SKIP LOCKED`, lease, fenced complete/fail, equal-jitter backoff). `raw_fetches` logging with hash dedupe. The per-poll state transaction (`ingest.py`), the worker and the poller. `make poll`, `make work`, `make ingest`. Decisions D-010 to D-013.
**Results:** The first real run covered 165 boards and 4,668 postings with every job `done`. An immediate rerun gave 0 new, 0 edited and 4,668 unchanged postings, and stored 165 hashes and no bodies. That is the M1 gate, on real data.
**Learned:**
- *A shared contract makes parallel work possible.* Writing `PostingInput` and the adapter signature first let three adapters and the worker be built at the same time without stepping on each other. Adding a fourth ATS is one module.
- *`now()` is frozen for a whole transaction.* It is the transaction's start time, so "was this row touched by this poll?" can't use it. Each poll reads `clock_timestamp()` once and compares rows against that `polled_at`.
- *SKIP LOCKED:* a second worker skips rows another transaction has locked instead of waiting for them, so concurrent workers each get a different job.
- *The fence token is (locked_by, attempts),* not just the worker name. Even the same worker reclaiming its own expired job can't commit with the stale claim.
- *Where a crash gets noticed:* a crashed worker can't record its own failure, so the next claim buries an expired job that has no attempts left.
- *Dedupe is the cache.* Storing a body only when its canonical-JSON hash changes keeps every fetch on record for the cost of a hash.
- *Real APIs differ from their docs.* Ashby puts `compensation` on each job, not at the top level, and sends an empty compensation object rather than null when pay is hidden. Lever's `lists` content often isn't `<li>` items.
**Mistakes:** _(fill in: what would you have done differently if you'd written it?)_
**Predictions vs. reality:** _(fill in: before reading the numbers, what did you expect the rerun to report, and how big did you think `raw_fetches` would be? It was about 28 MB per full set of distinct bodies, 1.9 MB for the largest board, and `postings` about 92 MB.)_
**Open questions:**
- Ashby sends a compensation object even when pay is hidden. Should M3 treat an empty `compensationTiers` as "no ground truth"? (All 3,343 Ashby postings have a non-null `ats_compensation` today.)
- Lever's `salaryDescription` holds pay text the extractor may need, but it is only in `ats_raw` today. Should it go into `description_html`? Adding it would change those postings' hashes.
- Should a posting that becomes unlisted on Ashby close? It does today, after 3 polls.
- Retention for `raw_fetches` against Neon's 0.5 GB: re-measure after a week of hourly runs.
**Interview story candidate?** yes: the "zero duplicates" gate is enforced by the database (a unique constraint, a partial unique index and a fenced commit), not by Python checks. It was proven by a rerun over 4,668 real postings.

## 2026-11-17 · M1 · Data model, seed load, polite HTTP and the Greenhouse client

**Built:** The M1 tables (`boards`, `postings`, `jobs`, `raw_fetches`) in migration 0002, documented in `DATA_MODEL.md`. A load step that upserts the seed CSV into `boards`. A shared HTTP layer that sends a descriptive User-Agent and sorts every response into ok, retryable or permanent. A Greenhouse client that validates a board and keeps each job's raw JSON. Decisions D-005 to D-009.
**Learned:**
- *Idempotency belongs in the database, not in Python.* A "does it exist?" check races when two pollers run at once. A unique constraint plus `INSERT … ON CONFLICT DO UPDATE` makes Postgres the referee, and a rerun becomes the normal update path (D-005).
- *Hash what feeds the model, store what feeds the UI.* "Edited" should mean "the extraction might change," so the content hash covers only the cleaned title, locations and text. Store `cleaner_version` alongside it, so a mass hash change can be explained (D-006).
- *Absence is the only signal for "closed," and it's noisy.* Wrongly closing a live posting is an error nobody sees, while staleness costs only a few hours. So a posting closes after 3 missed *successful* polls, and failed fetches don't count (D-007).
- *Leases rescue crashed jobs without a reaper.* The claim query treats an expired `running` job as claimable, `attempts` goes up at claim time so a job that keeps crashing ends up dead, and the final commit is fenced on the lease so a slow worker can't overwrite newer results (D-008).
- *Evidence logs go outside the state transaction.* `raw_fetches` matters most when something fails, so it can't sit in a transaction that those failures roll back (D-009).
- *One layer of backoff.* The HTTP layer retries only connection failures. Any response the server actually sent goes back to the queue, which decides when to retry.
- *If one job in a board is malformed, fail the whole board.* Dropping just that job would count as a missed poll and could eventually close a live posting.
- *Config and observations have different owners.* The CSV owns board config. The poller owns `last_polled_at` and similar columns, and a reload never touches them (D16).
**Mistakes:** Two Nov 16 decisions didn't survive the Nov 17 walkthrough. (1) Closing after *2* missed polls became *3*, once I priced out that wrongly closing a live posting is invisible while staleness costs only hours. (2) The content hash first included ATS pay; now it covers only what the LLM reads (title, locations, cleaned text), with pay stored untouched in `ats_compensation`. Lesson: a decision written before the schema exists is a draft, and walking through concrete scenarios (rerun, edit, crash) is what exposes the gaps. I also committed `docs/DECISIONS.pdf` by accident and removed it in the "M0 finished" commit, so check `git status` before committing.
**Predictions vs. reality:** None recorded. I didn't predict test results before running them this session. Next time, before running the seed upsert twice, write down the expected row count and whether `updated_at` should move.
**Open questions:** How large are real `content=true` responses, and what does that mean for `raw_fetches` retention on Neon's free tier? Is a 10-minute lease right once real board run times are measured?
**Interview story candidate?** yes: the lease plus fenced commit, and why a too-short lease would double-count `missed_polls` and close postings early.

## 2026-11-16 · M0 · Final design, seed list and scaffold

**Built:** The final design doc, the repo scaffold (Docker Compose Postgres, Alembic, CI with lint, types and tests), and a seed list of about 170 companies tagged with ATS, board token and stage.
**Learned:** Seed data needs verifying before it's trusted: the `verified` flag became `enabled`, and boards on out-of-scope ATSs (Gem, Rippling, custom) are left out entirely. Board tokens are stored exactly as the API needs them, because Ashby is case-sensitive.
**Mistakes:** I handed Teach-mode work to Claude. "Answer the design questions" and "write it" meant the first versions of the edited/closed decisions were Claude's reasoning, not mine, even though CLAUDE.md says Teach-area "Why" lines are mine to write. The decisions were sound, but the point of this project is that I can defend them in an interview. I also ran a lot of work through parallel subagents (seed list and scaffold at once), and `/usage` showed general-purpose subagents were 51% of my usage. Parallel agents are worth it for big independent chunks, not by default.
**Predictions vs. reality:** None recorded.
**Open questions:** When is delegating a Teach-area task worth losing the learning? (Pick a rule, e.g. delegate only when I can already explain the decision.)
**Interview story candidate?** no

## 2026-11-11 · M0 · Scoping: design choices before any prompt

**Built:** The first design doc and decisions D-001 to D-004.
**Learned:**
- *Postgres as the queue* (D-001): at this volume throughput doesn't matter. Keeping jobs and data in one database lets them share a transaction, and building `SKIP LOCKED` by hand is a learning goal in itself.
- *No agent framework* (D-002): nothing here is a multi-step agent, so raw SDKs teach what frameworks hide (schemas, retries, token accounting).
- *Model the data the way the world gives it* (D-003): postings publish several location-linked pay ranges, so `salary_ranges` is a list, and each range is scored separately so a wrong city can't hide behind a right one.
- *Permissive filters, strict ranking* (D-004): a posting that is wrongly filtered out is a miss nobody sees, while a borderline posting that gets through produces feedback. Precision is enforced at ranking, where it can be measured.
**Mistakes:** None recorded; this session's transcript isn't saved.
**Predictions vs. reality:** None recorded.
**Open questions:** How will "unknown" abstentions be scored in M3 so the model can't use them to slip past the filters (D-004's revisit condition)?
**Interview story candidate?** yes: D-004, choosing which errors stay visible so that feedback can catch them.
