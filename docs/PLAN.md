# AI Job Radar — Build Plan

AI Job Radar watches AI startup job boards, turns each posting into structured fields (skills, pay, seniority, remote policy), and emails people the roles that match them. It is built in seven milestones over three weeks (data first, then the LLM, then evals, then users), then run in production through week 8. I am its first user.

**Current milestone:** M3 (code complete 2026-11-29; waiting on golden-set labels)

## Roadmap

| Milestone | Dates | Build | Learn | Gate before moving on |
|---|---|---|---|---|
| M0 Scope and skeleton | Nov 11–12 | Design doc, skill taxonomy, repo, Postgres, CI | Defining "good" before writing a prompt | Success metrics written down |
| M1 Ingestion, no LLM yet | Nov 13–15 | Greenhouse, Ashby, Lever clients; queue; change detection | Idempotent jobs, change capture, data modeling | Reruns create zero duplicates |
| M2 Extraction and matching | Nov 16–18 | `PostingFacts` schema, cited fields, two-stage ranking | Structured outputs, grounding, model tiering, tracing | Every posting extracted and traced |
| **M3 Eval harness** | Nov 19–22 | Golden set, field and ranking metrics, judge, CI gate | Eval design, judge calibration, small-sample statistics | A bad prompt change fails CI |
| M4 Product surface | Nov 23–25 | Next.js app, match feed, streaming, email digest, feedback | Streaming UX, feedback as future eval data | A friend gets a sensible match email |
| M5 Harden and launch | Nov 27–29 | Retries, fallback, caching, cost budget, SLOs, deploy | Production failure modes, cost and latency | Live with 10 users and an SLO dashboard |
| M6 Operate and improve | Nov 30 – Jan 2 | Shadow runs, staged rollout, online evals, postmortem | Safe releases, closing the feedback loop | Four weeks of metrics, a published writeup |

About 42 hours over the first three weeks at 12–15 hours a week, then about 2 hours a week of running it while building Projects 2 and 3. M3 is the part interviewers will ask about most.

## Architecture

```
 Job boards ──▶ Poller + queue ──▶ Normalize + diff ──▶ LLM extraction
 (Greenhouse,    (every 6 hours,     (one postings        (small model, cited,
  Ashby, Lever)   Postgres queue)     schema; new,          validated in code)
                                      edited, closed)            │        │
                                                     every call  │        │
                                                       traced    ▼        ▼
 Prompt registry ──▶ Eval harness (CI)              Langfuse          Postgres
 (versioned,          (golden set + checks,         (traces, cost,    (postings, facts,
  saved on every row)  blocks bad releases)          latency)          llm_runs, feedback)
                            ▲                                              │
                            │ feedback becomes eval cases                  ▼
 Email digest ──▶ Users ◀── Next.js app ◀──────────────────────── FastAPI + matcher
 (weekly, Resend)  (friends,  (match feed, market page,            (filters, overlap,
                   alumni)     streaming)                           LLM re-rank top 20)
```

The top row runs without any users. The middle row is the quality loop, and the bottom row is what users see. User feedback flows back into the eval set.

## Stack

| Layer | Choice | Why |
|---|---|---|
| Pipeline and API | Python 3.12, httpx, FastAPI, Pydantic | Pydantic models double as structured-output schemas |
| Job queue | Postgres with `SELECT … FOR UPDATE SKIP LOCKED` | One less service, and you learn how queues actually work |
| Database | Postgres (Neon), pgvector only if needed | Known; Neon has a free tier |
| LLM calls | Anthropic and OpenAI SDKs directly, no framework | Learn the raw APIs first; two providers make fallback real |
| Tracing | OpenTelemetry into Langfuse | Vendor-neutral; Langfuse is named in FieldGuide's posting |
| Evals | pytest-style harness, results in Postgres | You own the metrics; Braintrust or LangSmith can come later |
| Web app | Next.js, TypeScript, Vercel AI SDK | The stack product-leaning roles ask for |
| Email | Resend | Simple transactional email |
| Hosting | API and workers on Railway or Fly.io, web on Vercel | Cheap, quick to deploy, and has staging environments |

---

## M0 — Scope and skeleton (Nov 11–12, about 4 hours)

Decide what "good" means before you write a single prompt.

**Build**

- [ ] One-page design doc (`docs/DESIGN.md`): who the user is, the alert they get, which fields you extract, what's out of scope
- [ ] Success metrics with your own targets: field accuracy (salary, seniority, track), skill precision and recall, match quality, p95 latency, cost per posting
- [ ] A fixed skill taxonomy (`docs/SKILLS.md` has the starting list of 34 skill codes from the 50-posting analysis)
- [ ] Repo with `pipeline/` (Python), `web/` (Next.js), `evals/`, `prompts/`, `infra/`; Docker Compose with Postgres; Alembic migrations
- [ ] GitHub Actions running lint, type checks and tests
- [ ] Seed list of about 150 companies: the 50 from the analysis plus the Fast AI Jobs Series A–C lists, each tagged with its ATS (Greenhouse, Ashby or Lever), board name and funding stage

**What you're learning**

- Scoping an LLM feature: deciding what the model does and what plain code does
- Writing success criteria first, so the evals in M3 have something to measure
- Designing a fixed output vocabulary (the taxonomy) so outputs can be scored

**Done when:** the design doc is committed, `docker compose up` runs, and CI is green.

## M1 — Ingestion pipeline, no LLM yet (Nov 13–15, about 8 hours)

Get a clean, stable stream of postings into Postgres. Most LLM product quality comes from this layer.

**Build**

- [x] ATS clients for the public, keyless job-board APIs: Greenhouse (`boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`), Ashby (`api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true`) and Lever
- [x] Poller on a schedule (every 6 hours is plenty) that enqueues one job per board; safe to run twice
- [x] Postgres job queue with attempts, exponential backoff and a dead-letter status
- [x] Normalizer: one `postings` schema across all three ATSs (company, title, location, departments, raw HTML, cleaned text, ATS compensation fields, first seen, last seen)
- [x] Change detection: new, edited (content hash changed) and closed (missing from the board) postings
- [x] Split each description into numbered paragraphs, stored with IDs, so the LLM can cite them in M2
- [x] Polite client: a descriptive User-Agent, low concurrency, caching of raw responses
- [ ] Two weeks of history for the seed list (collecting since 2026-11-21 via hourly cron; check again Dec 5)

**What you're learning**

- Idempotency: jobs that can crash and rerun without creating duplicates
- Change data capture: noticing edits and closures, not just new rows
- Data modeling for LLM inputs: clean text and stable paragraph IDs make every later step easier
- Free labels: Ashby can return structured compensation when the company publishes it, which gives you ground truth for salary extraction in M3
- Data etiquette: the content belongs to the employer, so link back to the original posting, don't republish full descriptions, and keep the project non-commercial

**Result (2026-11-21):** 165 boards, 4,668 postings, all jobs `done`. An immediate rerun gave 0 new, 0 edited, 4,668 unchanged and 0 new rows, and stored 165 hashes but no bodies. 183 tests pass, ruff and mypy are clean.

**Done when:** every board ingests cleanly; rerunning the poller creates zero duplicates; you can query "new Applied AI postings this week."

## M2 — LLM extraction and matching (Nov 16–18, about 8 hours)

Turn each posting into a structured record you can score, and rank postings for a person.

**Build: extraction**

- [x] Pydantic schema `PostingFacts`: role track (platform, product, forward-deployed, research, other), seniority, minimum years, salary min/max/currency (only if stated), location, remote policy, visa sponsorship, required skills and preferred skills (from the taxonomy only), and an evidence paragraph ID for every field
- [x] Extraction with a small, cheap model through raw provider SDKs, using structured outputs or tool calling for JSON
- [x] Validation in code: schema check, skills must be in the taxonomy, evidence IDs must exist, salary numbers must appear in the cited paragraph; one repair retry, then mark the posting as failed
- [x] Prompt registry: prompts in versioned files; the version is saved on every output row
- [x] `llm_runs` table: model, prompt version, input and output tokens, cost, latency, outcome
- [x] OpenTelemetry tracing into Langfuse for every call (built and tested with an in-memory exporter; no span has reached Langfuse yet)

**Build: matching**

- [x] User profile from a pasted resume, extracted into the same skill taxonomy, which the user can then edit
- [x] Two-stage ranking: hard filters in code (location, seniority, track), then a skill-overlap score, then a stronger model re-ranks the top 20 and writes a short "why it matches" plus "skills you'd need" note, citing the posting's paragraphs

**What you're learning**

- Structured outputs and schema design: what to ask the model and what to compute in code
- Grounding by reference: cite paragraph IDs that code can check, never free-text quotes
- Model tiering: a cheap model for high-volume extraction, a stronger one for the few re-ranked results
- Cost accounting from day one, and reading a trace to debug one bad output

**Status (2026-11-21):** code complete, nothing run against real APIs yet (no keys in `.env`). 548 tests pass (all providers faked), ruff and mypy strict are clean. Design choices are D-014 to D-021; tables are in `DATA_MODEL.md`.

**Live-run checks (need API keys, still open)**

- [x] Every open posting has a `posting_facts` row and an `llm_runs` row with a `trace_id`. Full backfill 2026-11-24: 4,668/4,668 `ok`, 0 failed, 0 untraced; 340 postings (7%) needed the repair retry, all fixed by it
- [x] Cost per posting known from `make cost` (estimate was $3–5 for the 4,668-posting backfill, D-014). Measured on the full backfill (2026-11-24): $2.87 total, $0.00061 per posting (the first 25-posting sample said $0.00040, but all 25 came from one company with short postings); prompt caching confirmed (5,630 cached tokens read on every call after the first)
- [ ] My own match feed (`make match PROFILE=me`) looks sensible, and the measured re-rank cost per run is compared with DESIGN's ≤ $0.05 per user per week. Measured 2026-11-25: $0.030 and $0.041 per run (~21-24 s), so one run a week fits the budget and daily (~$0.29/week) does not. The first feed was broken by stage-1 ties and fixed in D-022; whether the fixed feed is sensible is my call

**Prompt versions and `make eval`:** CLAUDE.md says any prompt change must bump its version and pass `make eval` before it's committed. `make eval` doesn't exist until M3, so that rule can't be satisfied yet. The three v1 prompts (`extract_posting`, `extract_profile`, `rerank`) are the baseline the M3 harness will measure first; don't change them before M3 without bumping the version.

**Done when:** every ingested posting has a validated `PostingFacts` record and a trace, you know the cost per posting, and your own match feed looks sensible.

## M3 — Eval harness (Nov 19–22, about 9 hours)

Make quality a number that can block a release. This is the milestone interviewers will ask about most.

**Build: extraction evals**

- [x] Golden set of about 200 postings, split by track, stage and ATS, labeled by you with a small Streamlit labeling tool; keep 20% as an untouched holdout (code built 2026-11-29). Done 2026-12-13: all 200 labeled. Dev (160): by me, 20 blind then the rest from Opus pre-labels (D-042), with fixes to the blind 20 (D-045). Holdout (40): labeled blind by a separate Claude subagent, not by me, so its skills and track scores are likely optimistic (D-048); first holdout run v1 vs v5 in D-048. Sampled: 200 postings (160 dev / 40 holdout) from 103 companies (redrawn without internships, D-033), D-025; labeling tool `make label`, D-024
- [x] Automatic labels: wherever the ATS publishes structured pay, location or remote status, use it as ground truth for those fields. Pay is independent truth; remote is a hint and only Remote/Hybrid are labeled; location isn't auto-labeled (D-026). 91 golden items have an auto label
- [x] Field-level metrics: exact match for seniority, track and remote policy; salary within tolerance; precision and recall for required and preferred skills (`evals/metrics.py`, D-027)
- [x] Code checks on every output: schema valid, evidence IDs exist, salary numbers appear in the cited text, no skills outside the taxonomy (M2's `validate.py`; the eval runs the same `extract_core`, D-029)

**Build: matching evals**

- [ ] Relevance labels: rate the top 20 results for 5–10 real profiles (yours plus friends'), then compute NDCG@10 and precision@5 (code built 2026-11-29; needs labels): `make label` → Relevance, `make eval-match`, D-030
- [ ] LLM-as-judge for whether each "why it matches" note is faithful to the posting; hand-label 50 notes first and report the judge's agreement with you (for example Cohen's kappa) before trusting it (code built 2026-11-29; needs labels): `make judge`, `make judge-calibrate`, D-031. Progress 2026-12-14: 100 notes labeled, judge_why v2 kappa 0.946 [0.826, 1.000] on 40 fresh notes with 12 planted negatives (`make plant`, D-052, D-053; real notes alone 0.781 [0.000, 1.000]). **Not trusted yet:** the labels are a Claude subagent's, not mine. Remaining: I label at least 20 notes blind (D-050)

**Build: the release gate**

- [x] Eval report with bootstrap confidence intervals, so you can tell noise from a real improvement (`make eval`; Clopper–Pearson for 0/1 metrics, paired bootstrap for comparisons, D-027)
- [x] GitHub Action that runs the suite whenever prompts or model config change, and fails on a regression past thresholds you set. The `eval-gate` CI job checks committed, stamped reports with no API calls (D-023, D-028); it stays inactive until every dev item is labeled (D-035). `default_min_drop = 0.02` confirmed 2026-11-29 (D-028)
- [x] Error-analysis notebook: read 30 failures, group them by type, fix the biggest group, re-run. Done 2026-12-10: v1's 405 wrong fields coded into 9 cause types (`evals/private/error_analysis_notes.extract_posting.v1.md`); fixed in prompts v2–v4; v4 is clearly better than v1 on 9 metrics with none worse (D-046)

**What you're learning**

- Eval design: datasets that look like real traffic, holdouts, and not overfitting prompts to your own test set
- Choosing metrics that match the product (does a missed match cost more than a bad one?)
- Ranking evals (NDCG, precision@k), the same tools search and recommendation teams use
- Judge calibration: an unchecked judge is just one more model you haven't measured
- Small-sample statistics: when a 2-point gain is just noise
- Error analysis, which is the real improvement loop: look at the data, sort failures into types, fix, measure

**Status (2026-11-29):** code complete, 818 tests pass, ruff and mypy strict are clean. The golden set is drawn but unlabeled, so no metric has a value yet. Design choices are D-023 to D-032; the workflow is in `runbook.md` → M3 evals.

**Status (2026-12-14):**
- Extraction evals done. extract_posting v5 is the latest prompt; holdout spent (D-048).
- Judge: calibrated on subagent labels; trusting it needs my 20 blind labels (above).
- Relevance labels: not started. They need real profiles (mine plus friends'), so they wait for M4 resume sign-up.
- M3 closes when those two label sets exist. Everything else moves on to M4.
- 953 tests pass.

**Done when:** a deliberately bad prompt change fails CI, and you have one before-and-after improvement backed by numbers. Met 2026-12-13: the gate failed on prompts v2 and v3 for real regressions (D-046), and v1 → v4 is clearly better on 9 metrics with none worse (D-046).

## M4 — Product surface (Nov 23–25, about 6 hours)

Put it in front of people, and capture every reaction as future eval data.

**Build**

- [ ] FastAPI endpoints: profile, match feed, posting detail, feedback (built 2026-12-04 with a dev auth stub, D-037–D-039, `docs/API.md`. 2026-12-14: `POST /me/profile/resume`, `GET /market/skills` and magic-link sign-in routes added, D-054–D-056). `web/` scaffolded (D-040, D-041); pages are placeholders
- [ ] Next.js app with magic-link sign-in: paste a resume, review the extracted skills, set filters (track, location, remote, minimum pay). 2026-12-14: profile page (D-057) and magic-link sign-in (D-055, D-059) built; not yet tried end to end in a browser
- [x] Match feed (2026-12-14, D-057): each card shows the extracted fields, the "why it matches" note, and a link to the original posting
- [x] Posting page: extracted fields with their evidence paragraphs highlighted (2026-12-14, D-057)
- [x] "What would I need to learn for this role?" streamed with the Vercel AI SDK, cached after the first generation (2026-12-14, D-060)
- [ ] Market page: skill frequency across all tracked postings, refreshed weekly (a live version of the 50-posting analysis). 2026-12-14: page built, computed per request rather than weekly (D-056)
- [ ] Weekly email digest of new matches through Resend, sent by a worker job. 2026-12-14: `make digest` built (D-058); not scheduled yet and Resend never called for real
- [ ] Feedback on every card and email (good match, not relevant, applied, wrong field), stored with the prompt version that produced it (data model and `POST /feedback` built, D-037; card buttons built 2026-12-14, D-059; email feedback links not built)

**What you're learning**

- Streaming UX: when it helps (long explanations) and when it doesn't (extraction)
- Designing feedback so it can become labeled eval data later
- One schema across the stack: the same shape drives the Pydantic models, the API and the UI

**Done when:** a friend signs up, pastes a resume and gets a match email with roles that make sense to them.

## M5 — Harden and launch (Nov 27–29, about 7 hours)

Make it survive real traffic and real failures, then launch. Thanksgiving (Nov 26) is a day off.

**Build**

- [ ] Retries with backoff and jitter, timeouts, and a circuit breaker for each provider
- [ ] Provider fallback (Anthropic and OpenAI); the fallback model must also pass the eval suite
- [ ] Graceful degradation: if extraction fails, show the posting with its raw ATS fields and a "details pending" label instead of hiding it
- [ ] Prompt caching on the long shared instructions; measure the savings alongside model tiering
- [ ] Rate-limit handling and a daily cost budget that alerts you
- [ ] SLOs with your own targets: new posting reaches matched users within N hours, extraction failure rate, p95 page load; a dashboard for each
- [ ] Runbook (`docs/runbook.md`) and incident log template
- [ ] Deploy: API and workers on Railway or Fly.io, web on Vercel, Postgres on Neon; secrets management; a staging environment
- [ ] Recruit 10–20 users: job-seeking friends, Cornell alumni, your network; onboarding message

**What you're learning**

- How LLM features fail in production: timeouts, 429s, 5xx errors, truncated or malformed output, and quality slowly drifting with nothing technically broken
- Cost and latency engineering with real numbers
- SLOs for LLM features: what to promise users and what to alert yourself on

**Done when:** it's live with at least 10 users, an SLO dashboard, and a first weekly cost report.

## M6 — Operate and improve (Nov 30 – Jan 2, about 2 hours a week)

Run it like a real product while you build Projects 2 and 3. This is what turns a demo into a production story.

**Build**

- [ ] Shadow runs: a new prompt or model version processes live postings in the background, and you compare it with the current one before switching
- [ ] Staged rollout: promote the winner to a slice of new postings first, then all of them
- [ ] Online evals: a nightly job samples recent outputs, runs the code checks and the judge, and posts a report
- [ ] Drift watch: flag skills and tool names the taxonomy doesn't cover yet (new frameworks show up often), then update the taxonomy on purpose
- [ ] Weekly feedback triage: review every "wrong field" and "not relevant," and add the good cases to the golden set
- [ ] One written postmortem for a real incident (there will be one), in `docs/postmortems/`
- [ ] Writeup: README with architecture, metrics and eval results; a 3-minute demo video; a blog post on how evals run your release process

**What you're learning**

- Releasing non-deterministic systems safely: shadow runs, staged rollouts, rollback
- Closing the loop: production, then feedback, then evals, then better prompts
- Telling the story with numbers, which is what your interviews will run on

**Done when:** you have four weeks of production metrics, one release your evals blocked, one improvement shipped with numbers, and a published writeup.

---

## Sources

- [Greenhouse Job Board API documentation](https://developers.greenhouse.io/job-board.html)
- [Ashby public job posting API documentation](https://developers.ashbyhq.com/docs/public-job-posting-api)
- [Fastcrw: Ashby job boards provider page (licence and attribution notes)](https://fastcrw.com/pergamon/ashby)
