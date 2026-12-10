"""Reading and writing eval files. Every eval module goes through these helpers.

JSONL keyed by `key`: one object per line, at most one line per key. Writes go to a
temporary file that is then renamed over the original, so a crash or Ctrl-C while
labeling can never leave a half-written labels file (rename is atomic on one disk).
Files are written sorted by key, so diffs of committed label files stay readable.
"""

import hashlib
import json
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from jobradar.evals import paths
from jobradar.evals.schema import AutoLabel, Manifest, PostingLabel, Snapshot, Split, Suggestion


class _Keyed(Protocol):
    key: str

    def model_dump_json(self) -> str: ...


def sha256_file(path: Path) -> str:
    """Hex sha256 of a file's bytes; "" when the file does not exist (no labels yet)."""
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_jsonl[T: BaseModel](path: Path, model: type[T]) -> dict[str, T]:
    """{key: item}. A missing file is an empty dict. A duplicate key is an error: it
    would mean two answers for one posting, and silently keeping one hides that."""
    items: dict[str, T] = {}
    if not path.exists():
        return items
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        item = model.model_validate_json(line)
        key = str(getattr(item, "key"))  # noqa: B009 - every keyed model has `key`
        if key in items:
            raise ValueError(f"{path}:{lineno}: duplicate key {key!r}")
        items[key] = item
    return items


def write_jsonl(path: Path, items: Iterable[_Keyed]) -> None:
    lines = [i.model_dump_json() for i in sorted(items, key=lambda i: i.key)]
    atomic_write_text(path, "".join(f"{line}\n" for line in lines))


def upsert_jsonl[T: BaseModel](path: Path, model: type[T], item: T) -> None:
    """Insert or replace the line for item.key."""
    items = read_jsonl(path, model)
    items[str(getattr(item, "key"))] = item  # noqa: B009
    write_jsonl(path, items.values())  # type: ignore[arg-type]


def read_manifest() -> Manifest | None:
    if not paths.MANIFEST.exists():
        return None
    return Manifest.model_validate_json(paths.MANIFEST.read_text(encoding="utf-8"))


def write_manifest(manifest: Manifest) -> None:
    data = manifest.model_dump(mode="json")
    data["items"] = sorted(data["items"], key=lambda i: i["key"])
    atomic_write_text(paths.MANIFEST, json.dumps(data, indent=2) + "\n")


def read_snapshots() -> dict[str, Snapshot]:
    return read_jsonl(paths.SNAPSHOTS, Snapshot)


def read_labels(split: Split) -> dict[str, PostingLabel]:
    return read_jsonl(paths.labels_path(split), PostingLabel)


def upsert_label(split: Split, label: PostingLabel) -> None:
    upsert_jsonl(paths.labels_path(split), PostingLabel, label)


def read_auto_labels() -> dict[str, AutoLabel]:
    return read_jsonl(paths.AUTO_LABELS, AutoLabel)


def read_suggestions() -> dict[str, Suggestion]:
    return read_jsonl(paths.SUGGESTIONS, Suggestion)
