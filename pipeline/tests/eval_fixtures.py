"""A throwaway eval tree for the runner, gate and error-analysis tests.

`eval_tree` points every `jobradar.evals.paths` constant at a tmp directory and copies the
real v1 extraction prompt and thresholds (baseline pinned to v1) there, so tests can edit
the prompt, labels or manifest without touching the repo. The golden set is ONE synthetic
posting (extract_fakes.PARAGRAPHS), labeled with exactly what `good_facts()` extracts, so a
perfect answer scores 1.0.
"""

import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from extract_fakes import PARAGRAPHS
from jobradar.evals import io, paths
from jobradar.evals.schema import GoldenItem, GoldSalaryRange, Manifest, PostingLabel, Snapshot

KEY = "greenhouse:examplo:1"
HASH = "hash-1"
REAL_PROMPTS = paths.PROMPTS
REAL_THRESHOLDS = paths.THRESHOLDS


@pytest.fixture
def eval_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    evals = tmp_path / "evals"
    data = evals / "data"
    for name, value in {
        "EVALS": evals,
        "DATA": data,
        "MANIFEST": data / "manifest.json",
        "AUTO_LABELS": data / "auto_labels.jsonl",
        "THRESHOLDS": evals / "thresholds.toml",
        "REPORTS": evals / "reports",
        "SNAPSHOTS": evals / "snapshots" / "postings.jsonl",
        "CACHE": evals / "cache",
        "PRIVATE": evals / "private",
        "PROMPTS": tmp_path / "prompts",
    }.items():
        monkeypatch.setattr(paths, name, value)
    (tmp_path / "prompts").mkdir()
    shutil.copy(REAL_PROMPTS / "extract_posting.v1.md", tmp_path / "prompts")
    evals.mkdir()
    # The tmp tree only has the v1 prompt, so pin the baseline to v1; the targets and
    # regression drops stay the real ones, so the gate tests exercise the committed rules.
    real = REAL_THRESHOLDS.read_text()
    pinned, n = re.subn(r'(?m)^baseline = ".*"$', 'baseline = "extract_posting.v1"', real)
    assert n == 1, "thresholds.toml must have exactly one top-level baseline line"
    (evals / "thresholds.toml").write_text(pinned)
    return tmp_path


def item(key: str = KEY, split: str = "dev", content_hash: str = HASH) -> GoldenItem:
    ats, board, external_id = key.split(":")
    return GoldenItem(
        key=key,
        ats=ats,
        board_token=board,
        external_id=external_id,
        company="Examplo",
        stage="A",
        content_hash=content_hash,
        split=split,  # type: ignore[arg-type]
        stratum="ai_track",
    )


def snapshot(key: str = KEY, content_hash: str = HASH) -> Snapshot:
    return Snapshot(
        key=key,
        content_hash=content_hash,
        company="Examplo",
        ats=key.split(":")[0],
        title="Senior Applied AI Engineer",
        url="https://jobs.example.com/examplo/1",
        locations=["San Francisco, CA"],
        departments=["Engineering"],
        paragraphs=[dict(p) for p in PARAGRAPHS],
        ats_compensation=None,
        ats_raw={},
    )


def gold(key: str = KEY, content_hash: str = HASH, **changes: object) -> PostingLabel:
    """The label `good_facts()` agrees with on every field."""
    label = PostingLabel(
        key=key,
        content_hash=content_hash,
        track=["product"],
        seniority="senior",
        years_min=5,
        salary_ranges=[
            GoldSalaryRange(
                location="San Francisco, CA",
                min=180000,
                max=220000,
                currency="USD",
                pay_type="annual_base",
            )
        ],
        locations=["San Francisco, CA"],
        remote_policy="hybrid",
        visa_sponsorship="yes",
        required_skills=["PY", "RAG"],
        preferred_skills=["EVALS"],
        labeled_at=datetime(2026, 11, 29, tzinfo=UTC),
    )
    return label.model_copy(update=changes)


def write_golden_set(
    labels: list[PostingLabel] | None = None, *, keys: list[str] | None = None
) -> None:
    """Manifest + snapshots for `keys` (default: the one KEY), and dev labels."""
    keys = keys or [KEY]
    io.write_manifest(
        Manifest(
            seed=1, created_at=datetime(2026, 11, 29, tzinfo=UTC), items=[item(k) for k in keys]
        )
    )
    io.write_jsonl(paths.SNAPSHOTS, [snapshot(k) for k in keys])
    io.write_jsonl(paths.labels_path("dev"), labels if labels is not None else [gold(KEY)])
