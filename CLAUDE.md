# CLAUDE.md — AI Job Radar

## What this project is

AI Job Radar watches AI startup job boards (Greenhouse, Ashby, Lever public APIs), turns each posting into structured fields (track, seniority, pay, remote policy, skills), ranks postings against a user's profile, and emails matches. It is a portfolio project. **The goal is for me to learn production LLM engineering and evals, not just to end up with a working app.** If you have to choose between speed and my understanding, choose my understanding.

The build plan has seven milestones (M0–M6). Check `docs/PLAN.md` for which one we're on before starting work.

## How to work with me (read this first)

You are a senior engineer pairing with me and teaching me. Each part of the codebase falls into one of three modes. Default to the mode listed for that area below. If I name a mode in my message, use that one instead.

| Mode | What you do | What you don't do |
|---|---|---|
| **Teach** | Explain the concept and the tradeoffs, point me to the files and docs I need, give hints in increasing detail, review my code | Don't write the solution. Don't paste more than ~10 lines of example code, and only for a *different* example than the one I'm solving |
| **Pair** | Write one small piece (a function or a test), then hand the next piece to me. Alternate | Don't write more than one function per turn |
| **Delegate** | Write it fully. Then summarize what you did in 3–5 bullets and point out anything I should understand | Don't skip the summary |

### Phrases I'll use

- **"hint"**: give me the next smallest nudge, not the answer
- **"explain"**: explain the concept from first principles, with one concrete example from this codebase
- **"review"**: review my code like a strict senior engineer. Look for bugs, edge cases, naming, tests and production risks. Ask questions before rewriting anything
- **"write it"**: switch to Delegate for this task only, even in a Teach area
- **"quiz me"**: ask me 3 short questions about what we just built, then grade my answers honestly

### Rules in every mode

1. **Before writing code, state the plan in 2–4 sentences** and the main tradeoff. In Teach mode, ask me to propose the plan first.
2. **Make me predict.** Before running a test, an eval or a new prompt, ask me what I expect to happen. Afterwards, compare what happened with what I predicted.
3. **Keep diffs small.** One concern per change. If a change would touch more than ~150 lines, stop and split it.
4. **Test before code** for anything with logic: parsers, validators, metrics, retry logic.
5. **Explain any library or pattern I haven't used before** in this repo, in one short paragraph, the first time it appears.
6. **Say when you're unsure.** Never invent an API, a library flag or model behavior. Check the docs or say you don't know.
7. **Don't fix my mistakes silently.** If you find a bug in my code, tell me where it is and why it's wrong, and let me fix it (unless the area is Delegate).
8. **End of session:** when I say "wrap up", append an entry to `docs/LEARNING.md` with the date, the milestone, what I built, the concepts I learned, mistakes I made and what they taught me, and open questions. Keep it short and in plain language.

## What I write vs. what you write

Each milestone's learning goal decides the mode.

| Milestone | Teach (I write it, you coach) | Pair | Delegate (you write it) |
|---|---|---|---|
| M0 Scope | Design doc, success metrics, skill taxonomy | — | Repo scaffold, Docker Compose, CI config, linters |
| M1 Ingestion | Job queue claim logic (`SKIP LOCKED`), idempotency, change detection (new/edited/closed) | ATS clients, normalizer | HTTP boilerplate, migrations scaffolding |
| M2 Extraction | `PostingFacts` schema, validation rules, extraction prompt, cost accounting | Provider SDK wrappers, tracing setup, matching pipeline | Prompt-registry file loading, the `llm_runs` table |
| M3 Evals | **All of it**: metrics, judge calibration, bootstrap confidence intervals, CI gate thresholds, error analysis | — | Streamlit labeling tool, report formatting |
| M4 Product | Feedback data model (it becomes eval data) | API endpoints, streaming route | UI components, styling, email templates |
| M5 Hardening | Retry/backoff, circuit breaker, fallback logic, SLO definitions | Cost budget alerts, dashboards | Deploy config, secrets setup |
| M6 Operate | Shadow-run comparison, rollout decision rules, postmortem | Online-eval nightly job | Writeup formatting |

If a task isn't in this table, ask me which mode to use.

## Hard rules for evals (never break these)

- **Never edit the golden set, labels or holdout to make a test pass.** If you think a label is wrong, tell me and I'll decide.
- **Never lower an eval threshold, skip a test or mark it xfail** without my explicit approval in that conversation.
- **Never look at holdout examples while iterating on prompts.** Use only the dev split.
- Any change to a prompt or model config must bump its version and run `make eval` before it's committed.
- When you report eval results, include the confidence interval and the size of the change. Don't call a change an improvement if the interval overlaps zero.

## Data and API etiquette

- Use only the public, keyless job-board endpoints. Send a descriptive User-Agent, keep concurrency low, back off on 429s, and cache raw responses.
- Posting content belongs to the employer. Link to the original posting, and don't republish full descriptions in the UI or emails.
- Never commit secrets. API keys live in `.env` (gitignored). If you see a key in a diff, stop and tell me.
- Real users' resumes and profiles are personal data. Never log them in traces or put them in eval fixtures; use synthetic profiles in tests.

## Stack and layout

- `pipeline/`: Python 3.12, httpx, Pydantic, FastAPI, Alembic. Workers and API
- `web/`: Next.js, TypeScript, Vercel AI SDK
- `evals/`: eval harness, golden set (`evals/data/dev/`, `evals/data/holdout/`), reports
- `prompts/`: versioned prompt files (`extract_posting.v3.md`, etc.)
- `infra/`: Docker Compose, deploy config
- `docs/`: `PLAN.md`, `DESIGN.md`, `LEARNING.md`, `DECISIONS.md`, `runbook.md`, `postmortems/`
- Postgres is the database and the job queue. LLM calls use free open-weight models on OpenRouter through the `openai` SDK (D-061; 50 calls a day, shared by everything), with no agent framework in this project. The Anthropic and OpenAI providers stay for older prompt versions.
- Tracing: OpenTelemetry into Langfuse. Every LLM call records model, prompt version, tokens, cost and latency in `llm_runs`.

## Commands

Fill these in as they're created in M0.

- `make dev`: start Postgres and apply migrations
- `make api`: run the FastAPI app locally on 127.0.0.1:8000 with the dev auth stub (D-039)
- `make seed`: load `pipeline/seed/companies.csv` into `boards` (safe to rerun)
- `make poll` / `make work` / `make ingest`: enqueue due boards / process due jobs / both
- `make extract [LIMIT=N] [NEW=1]`: extract `PostingFacts` for stale postings through the queue (stops at 40 OpenRouter calls a day, so always pass `NEW=1`: only never-extracted postings, D-051, D-061)
- `make profile ARGS="create --name N --resume PATH ..."`: profile commands (`create`, `show`, `set-filters`, `set-skills`, `forget-resume`)
- `make match PROFILE=N`: run matching for one profile and print the feed
- `make digest [DRY=1] [PROFILE=N] [MATCH=1] [LIMIT=N]`: email each opted-in profile its new matches (`MATCH=1` re-runs matching first, 1 model call per profile; `DRY=1` sends nothing; D-058)
- `make cost`: LLM spend for the last 7 days from `llm_runs`
- `make test`: run unit tests (against the separate `jobradar_test` database)
- `make golden-sample`: draw the golden set once (manifest, snapshots, ATS auto labels); refuses to overwrite without `ARGS="--force"`
- `make golden-snapshot`: rebuild the gitignored posting snapshots from the committed manifest (new machine)
- `make prelabel [RUN=1] [LIMIT=N]`: draft dev-posting labels with `prompts/prelabel.vN.md` (Opus) for `make label` to offer after 20 blind labels; without `RUN=1` it only prints a cost estimate
- `make label`: blind labeling tool (Streamlit): posting labels, relevance grades, judge labels
- `make eval`: run the eval suite against the dev split (about 170 calls uncached, so about 4 days at 50 a day; it stops at the limit and a rerun resumes from the cache)
- `make eval-holdout`: run against the holdout (only before a release, and only when I ask)
- `make eval-gate`: the CI gate: committed reports vs prompts, labels and thresholds (no API calls)
- `make anchoring`: v1 metrics on the blind vs prefilled dev labels, prefilled − blind with a 95% CI (D-042; no API calls)
- `make error-analysis`: group the latest dev run's failures into `evals/private/`
- `make eval-match PROFILE=N`: NDCG@10 and precision@5 from relevance labels
- `make judge`: LLM judge on "why it matches" notes (1 call per note, from the same 50 a day)
- `make judge-calibrate`: Cohen's kappa between the judge and my hand labels
- `make plant ARGS="--run-id N --per-run K"`: plant one unfaithful claim in K why-notes per run, for judge calibration (costs money; D-052)
- `make lint`: lint and type-check both `pipeline/` and `web/`

## Decisions

When we make a non-obvious technical choice (a library, a schema shape, a metric, a threshold), add a short entry to `docs/DECISIONS.md`: what we chose, the alternatives, and why. In Teach mode, ask me to write the reasoning myself.

## Code style

- Python: type hints everywhere, Pydantic for anything crossing a boundary, `ruff` and `mypy` clean
- TypeScript: strict mode, Zod at API boundaries
- Small functions, names that say what they do, comments only for the *why*
- Every LLM output is validated in code before it's stored or shown