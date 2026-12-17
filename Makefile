# Load local settings (DATABASE_URL, POSTGRES_*) from .env if it exists and
# pass them on to every command. Create it with: cp .env.example .env
-include .env
export

COMPOSE := docker compose -f infra/docker-compose.yml

.PHONY: dev down seed poll work ingest extract match profile cost test test-db test-web lint lint-pipeline lint-web eval eval-holdout \
	golden-sample golden-snapshot label prelabel eval-gate anchoring error-analysis eval-match judge judge-calibrate plant digest \
	api

# Start Postgres, wait for its healthcheck, then apply migrations.
# The API runs in the foreground in its own terminal: make api.
dev:
	$(COMPOSE) up --detach --wait
	cd pipeline && uv run alembic upgrade head

# The FastAPI app on http://127.0.0.1:8000 (docs at /docs), reloading on code changes.
# Dev auth is on here and only here: requests name a profile with an X-Dev-Profile
# header. It needs both variables below, and refuses to start with JOBRADAR_ENV=production
# (jobradar/api/deps.py). Bound to 127.0.0.1 so the stub is never reachable from outside.
API_PORT ?= 8000
api:
	cd pipeline && JOBRADAR_ENV=dev JOBRADAR_AUTH_MODE=dev_header \
	  JOBRADAR_CORS_ORIGINS=http://localhost:3000 \
	  uv run uvicorn jobradar.api.app:create_app --factory --reload \
	  --host 127.0.0.1 --port $(API_PORT)

# Load pipeline/seed/companies.csv into the boards table. Safe to rerun.
seed:
	cd pipeline && uv run python -m jobradar.seed

# Enqueue a poll_board job for every enabled board not polled in the last 6 hours.
# Safe to run twice: at most one active job per board exists (jobs_one_active_poll_idx).
poll:
	cd pipeline && uv run python -m jobradar.poller

# Process every due job (one board at a time, 1 s apart), then exit.
work:
	cd pipeline && uv run python -m jobradar.worker

# One full ingestion cycle. Run hourly from cron to build history (see docs/runbook.md).
ingest: poll work

# Extract PostingFacts for every stale posting (new, edited, or older prompt version),
# through the job queue. Costs money: LIMIT caps how many postings are enqueued and run.
#   make extract LIMIT=25
# NEW=1 extracts only postings never extracted, keeping facts from edits and older
# prompt versions (D-051):  make extract NEW=1
extract:
	cd pipeline && uv run python -m jobradar.extract_worker $(if $(LIMIT),--limit $(LIMIT)) $(if $(NEW),--new-only)

# Run matching for one profile and print its feed:  make match PROFILE=me
match:
	@test -n "$(PROFILE)" || { echo "usage: make match PROFILE=<name>" >&2; exit 1; }
	cd pipeline && uv run python -m jobradar.match --profile "$(PROFILE)"

# Profile commands, passed straight through. Examples:
#   make profile ARGS="create --name me --resume ~/resume.md --min-pay 150000"
#   make profile ARGS="show --name me"
profile:
	cd pipeline && uv run python -m jobradar.profiles $(ARGS)

# LLM spend for the last 7 days, by purpose / model / prompt version (from llm_runs).
cost:
	cd pipeline && uv run python -m jobradar.llm_runs

# Stop Postgres. The data volume is kept.
down:
	$(COMPOSE) down

# Tests use their own database so they never touch (or slow down on) the dev data:
# each test empties the tables inside a rolled-back transaction, which took ~7 s per test
# against the full 4,668-posting backfill. Created and migrated on demand; safe to rerun.
TEST_DB ?= jobradar_test
# Defaults match .env.example, so CI (which has no .env) builds the same URL.
POSTGRES_USER ?= jobradar
POSTGRES_PASSWORD ?= jobradar
POSTGRES_PORT ?= 5440
TEST_DATABASE_URL ?= postgresql+psycopg://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@localhost:$(POSTGRES_PORT)/$(TEST_DB)

# jobradar.testdb exits 2 when no server is reachable: then migrations are skipped too and
# the database tests skip themselves (the CI job without Postgres relies on this).
test-db:
	@cd pipeline && export DATABASE_URL=$(TEST_DATABASE_URL); \
	uv run python -m jobradar.testdb; rc=$$?; \
	if [ $$rc -eq 0 ]; then uv run alembic upgrade head; elif [ $$rc -ne 2 ]; then exit $$rc; fi

test: test-db
	cd pipeline && DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest

# Both halves; CI runs them as separate jobs (lint-pipeline needs uv, lint-web needs Node).
lint: lint-pipeline lint-web

lint-pipeline:
	cd pipeline && uv run ruff check .
	cd pipeline && uv run ruff format --check .
	cd pipeline && uv run mypy

# ESLint, Prettier check, then TypeScript. Needs `npm ci` in web/ first (Node from web/.nvmrc).
lint-web:
	cd web && npm run lint
	cd web && npm run format:check
	cd web && npm run typecheck

# Vitest unit tests for web/ (no backend needed).
test-web:
	cd web && npm test

# --- M3 evals (jobradar/evals/) -----------------------------------------------------
# Posting text and anything from a real profile stay in gitignored evals/ folders; only
# ids, labels and numbers are committed (jobradar/evals/paths.py).

# Draw the golden set from the database: manifest, snapshots, holdout split, ATS labels.
golden-sample:
	cd pipeline && uv run python -m jobradar.evals.sample $(ARGS)

# Rebuild the gitignored snapshots for an existing manifest (e.g. on a new machine).
golden-snapshot:
	cd pipeline && uv run python -m jobradar.evals.sample --snapshot-only

# Draft labels for unlabeled dev postings, offered in `make label` after 20 blind labels.
# Without RUN=1 it only prints a cost estimate.  make prelabel RUN=1 LIMIT=5
prelabel:
	cd pipeline && uv run python -m jobradar.evals.prelabel $(if $(RUN),--run) $(if $(LIMIT),--limit $(LIMIT))

# The blind labeling tool (Streamlit) at http://localhost:8501
label:
	cd pipeline && uv run --group evals streamlit run src/jobradar/evals/label_app.py

# Extraction eval on the dev split (a cache miss uses one of the 50 free calls a day, D-061; rerun to resume).
eval:
	cd pipeline && uv run python -m jobradar.evals.runner --split dev $(ARGS)

# Only before a release, and only when I ask (CLAUDE.md).
eval-holdout:
	cd pipeline && uv run python -m jobradar.evals.runner --split holdout $(ARGS)

# The CI gate: checks committed reports against prompts, labels and thresholds. No API calls.
eval-gate:
	cd pipeline && uv run python -m jobradar.evals.gate

# Group the latest dev run's failures for reading (writes to gitignored evals/private/).
anchoring:
	cd pipeline && uv run python -m jobradar.evals.anchoring $(ARGS)

error-analysis:
	cd pipeline && uv run python -m jobradar.evals.error_analysis $(ARGS)

# Ranking eval (NDCG@10, precision@5) from your relevance labels:  make eval-match PROFILE=me
eval-match:
	cd pipeline && uv run python -m jobradar.evals.matching $(if $(PROFILE),--profile $(PROFILE)) $(ARGS)

# LLM-as-judge for "why it matches" notes, and its agreement with your hand labels.
judge:
	cd pipeline && uv run python -m jobradar.evals.judge run $(ARGS)

judge-calibrate:
	cd pipeline && uv run python -m jobradar.evals.judge calibrate $(ARGS)

# Planted unfaithful notes for judge calibration (D-052; costs money):
# make plant ARGS="--run-id 111 --run-id 112 --per-run 6"
plant:
	cd pipeline && uv run python -m jobradar.evals.plant $(ARGS)

# Weekly digest of new matches. DRY=1 renders and counts only; MATCH=1 re-runs matching
# first (1 model call per profile, from the 50 free calls a day). Needs JOBRADAR_DIGEST_SECRET (D-058).
#   make digest DRY=1    make digest PROFILE=me LIMIT=5
digest:
	cd pipeline && uv run python -m jobradar.digest $(if $(DRY),--dry-run) $(if $(PROFILE),--profile "$(PROFILE)") $(if $(MATCH),--match) $(if $(LIMIT),--limit $(LIMIT))
