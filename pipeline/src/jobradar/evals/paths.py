"""Where eval data lives. Paths are relative to the repo root (one level above pipeline/).

evals/
  data/manifest.json            committed   GoldenItem list (ids + hashes, no text)
  data/dev/labels.jsonl         committed   PostingLabel, one per line
  data/holdout/labels.jsonl     committed   never read while iterating on prompts
  data/auto_labels.jsonl        committed   AutoLabel from ATS fields (no text)
  thresholds.toml               committed   the CI gate's thresholds
  reports/                      committed   EvalReport JSON + a Markdown summary
  snapshots/postings.jsonl      gitignored  Snapshot: the labeled text
  cache/                        gitignored  model outputs keyed by prompt+model+hash
  private/                      gitignored  anything derived from a real profile
"""

from pathlib import Path

from jobradar.evals.schema import Split

REPO_ROOT = Path(__file__).resolve().parents[4]
EVALS = REPO_ROOT / "evals"
DATA = EVALS / "data"
MANIFEST = DATA / "manifest.json"
AUTO_LABELS = DATA / "auto_labels.jsonl"
THRESHOLDS = EVALS / "thresholds.toml"
REPORTS = EVALS / "reports"
SNAPSHOTS = EVALS / "snapshots" / "postings.jsonl"
CACHE = EVALS / "cache"
PRIVATE = EVALS / "private"
# Pre-label suggestions (evals/prelabel.py): derived from posting text, so gitignored.
SUGGESTIONS = PRIVATE / "suggestions.jsonl"
PROMPTS = REPO_ROOT / "prompts"


def labels_path(split: Split) -> Path:
    return DATA / split / "labels.jsonl"
