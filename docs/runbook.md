# Runbook

> Fill this in during M5. Each section gets real commands and dashboard links once they exist. Keep it short enough to follow at 2 a.m.

## Service map

| Component | Where it runs | How to check it's healthy | Logs |
|---|---|---|---|
| Poller + workers | _Railway / Fly.io_ | | |
| FastAPI | | `GET /healthz` | |
| Next.js app | Vercel | | |
| Postgres | Neon | | |
| Langfuse | | | |
| Email (Resend) | | | |

## SLOs

| SLO | Target | Measured by | Alert when |
|---|---|---|---|
| New posting reaches matched users | within _N_ hours | | |
| Extraction failure rate | below _X_% per day | `llm_runs.outcome`, `posting_facts.status` | |
| p95 page load | below _N_ ms | | |
| Daily LLM cost | below $_N_ | `make cost` / `llm_runs.cost_usd` | 80% of budget |

## Ingestion (M1, runs locally until M5)

**Run it.** `make dev` (Postgres + migrations), `make seed` (CSV → `boards`), then `make ingest` (enqueue due boards, then process every job). One full cycle over 165 boards takes about 3.5 minutes, one board at a time.

**Build history.** Run a cycle every hour; boards are only fetched when they are 6 hours stale (D-013). On macOS use the launchd agent in `infra/launchd/` rather than cron: cron has no Homebrew `PATH` (so `uv` isn't found) and skips runs while the laptop sleeps. (The cron line that used to be here was never installed; nothing was ingested from 2026-11-24 to 2026-12-13.)

```
cp infra/launchd/com.jobradar.ingest.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.jobradar.ingest.plist
launchctl print gui/$(id -u)/com.jobradar.ingest | grep -E 'state|last exit'   # check
tail -f ~/Library/Logs/jobradar-ingest.log                                      # watch
launchctl bootout gui/$(id -u)/com.jobradar.ingest                              # stop
```

It runs at load and then every hour. Docker (Postgres) must be running. The repo lives at `~/Code/JobRadar` (moved from `~/Documents/Projects/JobRadar` on 2026-12-13) because macOS blocks launchd jobs from `~/Documents` (`make: getcwd: Operation not permitted`); giving `/bin/zsh` Full Disk Access would also work but grants every background zsh script access to all files. If you move the repo, update the `cd` path in the plist and reinstall. `bootstrap` failing with `5: Input/output error` usually means the agent is already loaded (copying the plist can load it); check with `launchctl print`. Check it's working with `SELECT max(last_polled_at) FROM boards;`, which should be under ~7 hours old.

**Health checks** (`docker compose -f infra/docker-compose.yml exec postgres psql -U jobradar`):

```sql
-- Job states: anything other than done/queued deserves a look.
SELECT status, count(*) FROM jobs GROUP BY 1;

-- Dead jobs and why.
SELECT b.ats, b.board_token, j.attempts, j.last_error, j.finished_at
FROM jobs j JOIN boards b ON b.id = j.board_id
WHERE j.status = 'dead' ORDER BY j.finished_at DESC;

-- Boards failing repeatedly or not polled for a day.
SELECT ats, board_token, consecutive_failures, last_polled_at FROM boards
WHERE enabled AND (consecutive_failures > 0 OR last_polled_at < now() - interval '1 day');
```

**Log lines to watch for:**
- `went from N jobs to 0`: a board's postings close after 3 empty polls (D-007). Check the careers page within 12 hours. If the company moved ATS, update the seed CSV.
- `lease lost`: two workers handled one board. It's harmless once, but if it repeats, a run is taking longer than the 10-minute lease.
- `board lists the same posting more than once`: the ATS returned a duplicate. The first copy was kept.

**Replay a fetch.** `raw_fetches` holds every response. A row with `body IS NULL` was identical to an earlier one; get it with `raw_fetches.body_for(conn, board_id, body_sha256)` (D-012).

## Extraction and matching (M2, runs locally until M5)

**Setup.** Put real keys in `.env` (never in `.env.example`):

| Key | Needed for | Without it |
|---|---|---|
| `ANTHROPIC_API_KEY` | `make extract`, `make profile ARGS="create ..."` | Those commands stop with an error naming the variable |
| `OPENAI_API_KEY` | `make match` (re-rank) | Same |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Traces in Langfuse | Tracing is off; everything still runs, and `llm_runs` still records every call |

Run `make dev` once after pulling M2, so migration 0003 is applied.

**Commands.**

| Command | What it does |
|---|---|
| `make extract LIMIT=25` | Enqueue up to 25 stale postings and extract them. Costs money; drop `LIMIT` for all of them. Ends with a summary line: ok / failed / not finished, cost total and per posting, latency p50 / p95 |
| `make profile ARGS="create --name me --resume ~/resume.md --min-pay 150000 --location 'New York, NY'"` | Extract a profile from a resume. Also `--track`, `--seniority` (repeatable) and `--no-remote` |
| `make profile ARGS="show --name me"` / `set-skills --name me CODE ...` / `forget-resume --name me` | Show facts and filters (never the resume), replace skill codes, delete the stored resume text |
| `make profile ARGS="set-filters --name me --track platform --seniority mid --location US --min-pay 150000"` | Replace the hard filters (same flags as `create`); any flag left out means no constraint |
| `make test` | Unit tests against a separate `jobradar_test` database (created and migrated on demand by `make test-db`), never the dev data |
| `make match PROFILE=me` | Run both matching stages and print the feed (links to the original postings, never descriptions) |
| `make cost` | LLM spend for the last 7 days by purpose, model and prompt version (from `llm_runs`) |

**First live run.** `make extract LIMIT=25`, then read the 25 rows (the failed-extractions query below, plus a few `ok` rows next to their postings) before running the rest. Check `make cost`: cost per posting, and whether `cache_read_tokens` is non-zero (D-014).

**Health checks.**

```sql
-- Outcome counts per purpose, last 24 hours. Anything but ok deserves a look.
SELECT purpose, outcome, count(*), round(sum(cost_usd), 4) AS cost_usd
FROM llm_runs WHERE created_at > now() - interval '1 day'
GROUP BY 1, 2 ORDER BY 1, 2;

-- Failed extractions grouped by issue field: the biggest group is the one to fix.
SELECT i ->> 'field' AS field, count(*)
FROM posting_facts f CROSS JOIN LATERAL jsonb_array_elements(f.issues) AS i
WHERE f.status = 'failed'
GROUP BY 1 ORDER BY 2 DESC;

-- Pay disagreements with the ATS (the ATS value is what users see).
SELECT count(*) FROM posting_facts WHERE pay_disagreement;

-- Stale postings: open, and no facts, edited since, or an older prompt version.
-- Replace 1 with the current extract_posting version.
SELECT count(*) FROM postings p LEFT JOIN posting_facts f ON f.posting_id = p.id
WHERE p.status = 'open'
  AND (f.posting_id IS NULL OR f.content_hash <> p.content_hash
       OR f.prompt_version IS DISTINCT FROM 1);

-- Extract jobs that are stuck or dead.
SELECT status, count(*) FROM jobs WHERE kind = 'extract_posting' GROUP BY 1;
```

The per-issue detail and the pay-disagreement listing are in `DATA_MODEL.md` → Useful queries.

**Re-extract after a prompt change.** Copy `prompts/extract_posting.vN.md` to `vN+1`, bump `version` in its frontmatter (it must match the file name), and make the change there. Model, `max_tokens` and effort live in the frontmatter too, so a model change is also a new version. Every open posting is now stale; run `make extract LIMIT=25` first, compare with the previous version (`make cost`, the failure queries), then run the rest. From M3 on, `make eval` must pass and its report be committed with the new version (see M3 evals below). A `failed` row on the current hash and version is never retried on its own; only an edit or a new prompt version redoes it.

**Log lines to watch for:**
- `pay disagrees with the ATS`: expected now and then; many in one run means the salary rules in the prompt are off.
- `lease lost, results discarded`: as for ingestion. The `llm_runs` rows of that attempt are still there.
- `dropped rerank item` / `rerank ... feed uses stage-1 order`: the re-rank output failed validation or the call failed; the feed is still shown in overlap-score order.
- `stored facts no longer parse, skipped`: the `PostingFacts` schema changed without a prompt version bump. Bump it and re-extract.

### Refusals or truncation
1. `SELECT outcome, error, posting_id FROM llm_runs WHERE outcome IN ('refused', 'truncated') ORDER BY created_at DESC;`
2. Refusals: open the posting (link, not the stored text) and the trace. A few odd postings are fine; they stay `failed` with no retry (D-017).
3. Truncation: compare `output_tokens` with the prompt's `max_tokens` (8,000). If real postings hit it, raise `max_tokens` in a new prompt version and re-extract.

### Extraction cost spike
1. `make cost`, then the cost-per-posting query in `DATA_MODEL.md` grouped by prompt version.
2. Check `attempt = 2` share (repair retries doubling the cost), `cache_read_tokens` dropping to 0 (the system prompt changed or stopped caching), or a mass re-extraction (a prompt bump or a cleaner bump that changed every hash).
3. Stop a run in progress with Ctrl-C: the current job's lease expires and is picked up next time; nothing is lost.

## M3 evals

Run `make dev` once after pulling M3, so migration 0004 (the `eval_extract` and `judge` purposes) is applied. Decisions: D-023 to D-031. Labeling rules: `docs/LABELING.md`.

**Extraction workflow.**

1. `make golden-sample`: once, ever. Draws the 200-posting golden set (160 dev / 40 holdout) from the database, writes the manifest, the snapshots and the ATS auto labels. Refuses to overwrite an existing manifest without `ARGS="--force"`, because labels refer to it. Don't redraw.
2. `make golden-snapshot`: on a new machine or a fresh database (after `make ingest`). Rebuilds the gitignored snapshots from the committed manifest. A posting whose text changed since sampling prints a loud warning and keeps its old snapshot if there is one; a posting that is gone is reported as missing.
3. `make label`: label dev postings in the blind tool (http://localhost:8501), following `LABELING.md`.
4. `make eval`: run the current prompt on every labeled dev posting, score it, write `evals/reports/extraction.dev.<prompt>.v<N>.{json,md}`, and print the paired comparison with the baseline. `ARGS="--limit 10"` is a smoke run that writes no report.
5. `make error-analysis`: write `evals/private/error_analysis.<prompt>.v<N>.md` from the cached run. Read about 30 failures, name the error types, fix the biggest group in a **new** prompt version, and go back to step 4.
6. `make eval-gate`: what CI runs. Commit the reports from step 4 (for the new version and the baseline) before pushing.

**Matching workflow.** `make match PROFILE=me`, then grade the run in `make label` → Relevance (0–3), then `make eval-match PROFILE=me` (NDCG@10, precision@5, coverage, stage-1 vs final). For the judge: label about 50 notes in `make label` → Judge labels, `make judge ARGS="--labeled"` to judge exactly those notes, then `make judge-calibrate`. The judge gates nothing until kappa ≥ 0.6 (DESIGN §6).

**What uses the free quota.** All prompts now name a free OpenRouter model, capped at 50 calls per UTC day across every command (D-061). `make cost` should show $0; anything else is a bug.

| Command | Calls |
|---|---|
| `make eval`, `make eval-holdout` | One extraction call per labeled posting (plus a repair retry where needed) on a cache miss: about 170 for the dev split, so about 4 days. It stops at the limit; run it again after 00:00 UTC to resume. Don't run `make extract` meanwhile. Cached reruns use none: outcomes are cached by (prompt sha256, model, posting key, content hash). Relabeling never re-calls the model. `ARGS="--no-cache"` starts over |
| `make judge` | One per note; notes that already have a verdict are skipped unless `--force`. `--limit N` caps it |
| `make extract NEW=1` | One per new posting; stops at 40 a day to leave 10 for matching and learn notes. Never leave out `NEW=1`: re-extracting everything would take months |
| `make match`, a learn note, a profile from a resume | One each |
| `make plant`, `make prelabel` | Still on paid models; they refuse to run without those keys |
| Everything else | None |

Eval spend shows in `make cost` under `eval_extract` and `judge`, apart from production.

**Committed vs gitignored.**

| Committed (ids, labels, numbers) | Gitignored (text, personal data) |
|---|---|
| `evals/data/manifest.json`, `evals/data/{dev,holdout}/labels.jsonl`, `evals/data/auto_labels.jsonl`, `evals/thresholds.toml`, `evals/reports/` | `evals/snapshots/` (posting text), `evals/cache/` (model outputs), `evals/private/` (relevance labels, judge labels and verdicts, matching report, error analysis, `auto_labels_all.jsonl`) |

Before committing, check `git status` shows nothing under the gitignored folders, and no posting text in a report.

**When the gate fails.** Each line of `EVAL GATE FAILED` names one problem:

| Message | Fix |
|---|---|
| `no dev report for extract_posting vN at ...` | Run `make eval ARGS="--prompt-version N"` and commit the report |
| `the prompt file changed since its report was made` | You edited a prompt in place. Revert it and put the change in a new `vN+1` file (bump `version` in the frontmatter), then `make eval`. Only if the edit really belongs to vN: re-run `make eval` for it and commit |
| `report is for model X, the prompt now says Y` | A model change is a version bump: new prompt file, then `make eval` |
| `the manifest changed` / `the dev labels changed` | Labels or the manifest changed after the report. Re-run `make eval` for the current prompt **and** the baseline (cached, so free) and commit both reports |
| `report scores N items but there are M dev labels (a --limit run?)` | The report came from a smoke run or older labels. Re-run `make eval` without `--limit` |
| `<metric> = 0.xxx, needs >= T: FAIL` | Below a DESIGN §6 target. Run `make error-analysis`, fix the biggest error group in a new prompt version. Never lower the threshold without my approval |
| `<metric> missing from the report` / `has no value (n = 0)` | No labeled posting exercises that metric (e.g. no labeled salaries). Label more postings of that kind |
| `<metric>: -0.0xx [lo, hi] ...: FAIL` | A clear regression against the baseline (whole paired CI below 0 and a drop ≥ 0.02). Read the error analysis for the new version; don't ship it |
| `gate inactive: k/n dev items labeled; activates when every dev item is labeled` | Not a failure: the gate passes until every dev item in the manifest has a label (D-035). A "not in the manifest" warning means a dev label's key isn't a dev item; ask before touching the labels file |

**The holdout.** Never read holdout labels or holdout results while iterating on a prompt; `make error-analysis` only reads dev for this reason. `make eval-holdout` runs only before a release, and only when I ask for it. Labeling holdout postings in `make label` is fine; looking at how the model does on them is what spoils them.

## API (M4, runs locally until M5)

- Start: `make dev`, then `make api` (127.0.0.1:8000, uvicorn reload). Health: `GET /healthz`, which also checks Postgres. Logs are uvicorn's access log (paths only, never bodies).
- Call it as a profile (dev stub, D-039): `curl -H "X-Dev-Profile: <name>" localhost:8000/me/feed`. Endpoint shapes: `docs/API.md`.
- 401 everywhere: `JOBRADAR_AUTH_MODE` or `JOBRADAR_ENV` is unset (expected in production until sign-in). Startup error "dev-only stub is refused": dev auth was enabled with `JOBRADAR_ENV=production`.
- Recent feedback: `SELECT kind, count(*) FROM feedback WHERE created_at > now() - interval '7 days' GROUP BY 1`.
- `alembic downgrade` below 0005 refuses while `feedback` has rows. Export them first; never delete feedback to make a downgrade pass (it is future eval data, D-037).
- Web: `cd web && nvm use && npm ci && npm run dev`, with `JOBRADAR_API_URL=http://127.0.0.1:8000` (see `web/.env.example`).

## Weekly digest (M4, scheduled locally, not installed)

`infra/launchd/com.jobradar.digest.plist` runs every Monday at 09:00 local time:
1. `make extract NEW=1 LIMIT=3000`: facts for postings never extracted. The free tier stops it at 40 calls a day (D-061), and a week brings about 200 new postings, so also run `make extract NEW=1` on the other days.
2. `make digest MATCH=1`: re-matches every opted-in profile (1 model call each) and emails each one its new matches.

It is **not installed**. Installing it sends real email every week. As of 2026-12-14 it would send nothing, for these reasons:

**Prerequisites, all needed before installing:**
- **OpenRouter key and quota.** If the free model is down or the quota is spent, extraction stops early and the job still exits cleanly, so the digest goes out with only the postings extracted earlier. Check: `make cost`, or the latest `extract_posting` rows in `llm_runs`.
- **Your profile has a real email address.** `me` and `synth-ml` have none, and the digest skips profiles without one. Sign in through the web app with your address; that creates a new profile, so copy your facts and filters over. Never leave the digest on for a synthetic address: `@example.com` doesn't accept mail, and bounces hurt the sender's reputation. Turn those profiles off on `/profile` or with `PATCH /me/profile {"digest_enabled": false}`.
- **Resend.** Create an API key and verify a sender domain. `.env` already has the M4 block (added 2026-12-14, with a generated `JOBRADAR_DIGEST_SECRET` and `JOBRADAR_ENV=dev`). Fill in `RESEND_API_KEY` and `JOBRADAR_EMAIL_FROM` (e.g. `JobRadar <digest@your-verified-domain>`), then change `JOBRADAR_EMAIL_BACKEND=console` to `resend`. The Makefile loads `.env`, so launchd needs nothing else. Keep the secret stable: changing it breaks the unsubscribe and feedback links in every email already sent.
- **Links.** Outside dev mode the digest refuses non-https links, because each email carries signed unsubscribe and feedback links. `.env` sets `JOBRADAR_ENV=dev` until M5 deploys the app, so the emails link to `localhost`: the links (unsubscribe and the "Good match" / "Not relevant" votes included) only work on this laptop while `make api` and the web app are running. Fine for emailing yourself; not for anyone else.
- **Ingestion running** (`com.jobradar.ingest`), or there are no new postings to match.

**Try it before installing.** These run the same steps by hand; the first two use the free quota:
```
make extract NEW=1 LIMIT=25          # small sample; check it says ok, not api_error
make digest DRY=1 MATCH=1            # runs matching, sends nothing; prints who would get mail
make digest PROFILE=<you>            # one real email to yourself
```

**Install, check, stop:**
```
cp infra/launchd/com.jobradar.digest.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.jobradar.digest.plist
launchctl print gui/$(id -u)/com.jobradar.digest | grep -E 'state|last exit'
tail -f ~/Library/Logs/jobradar-digest.log
launchctl bootout gui/$(id -u)/com.jobradar.digest
```
`RunAtLoad` is false, so installing never sends mail by itself. A Monday missed while the laptop slept runs once after wake. The last log line is the summary, for example `digest: 1 profile(s), sent 1 email(s) with 7 posting(s); no new matches 0, stale run 0, no ok run 0, failed 0`. `failed` counts both a failed send and a failed re-match (the log line above it says which); a failed send is retried next week. `no ok run` means the profile has never had a successful match run. A posting is recorded in `digest_sends` only after its email is sent, so a crash mid-run never marks unsent postings as sent.

## Common incidents

### Provider outage or 429s / 5xx spike
1. Check the provider status page and the error rate in `llm_runs`.
2. Confirm the circuit breaker opened and traffic moved to the fallback provider.
3. If both providers are failing: postings still show with raw ATS fields ("details pending"). Pause the extraction worker if retries are burning budget.
4. After recovery: re-enqueue failed extractions.

### A job board's API changed or started failing
1. Find the failing board in the dead jobs (query above). `malformed board: …` names the field the adapter rejected; `HTTP 404` usually means the token changed or the company left that ATS.
2. Pull the body that failed from `raw_fetches` (latest row for that board) and compare it with an older good one.
3. Fix the adapter in `pipeline/src/jobradar/ats/`, and add a made-up fixture with the new shape plus a test. The next `make ingest` re-enqueues the board automatically, because a dead job is no longer active.

### Extraction quality dropped (nothing technically broken)
1. Check the nightly online-eval report and recent "wrong field" feedback.
2. Compare the current prompt and model version with the last good one in `llm_runs`.
3. Roll back the prompt version flag if a recent change caused it. Then add the failing cases to the golden set.

### Cost spike
1. Group `llm_runs` by model and prompt version for the last 24 hours.
2. Look for retry loops, a cache miss rate change, or traffic routed to the expensive model.
3. Lower the daily budget cap if needed while you investigate.

### Bad emails sent to users
1. Pause the digest job.
2. Identify affected users and the prompt version that generated the matches.
3. Write a postmortem (`docs/postmortems/`).

## Rollback

- **Prompt or model change:** flip the version flag back to the last good version; no deploy needed.
- **Code change:** redeploy the previous release on the hosting platform.
- **Migration:** _document the down-migration process here._
