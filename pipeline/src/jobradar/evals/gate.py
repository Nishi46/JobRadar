"""The CI eval gate (`make eval-gate`): is the committed eval report still the truth?

CI can't run the eval itself (that needs an API key, costs money, and the posting text
is gitignored). Instead the gate checks that someone ran `make eval` on exactly what is
committed, and that the result is good enough. No network, no database, no API key:
it reads committed files only.

Steps:

1. The prompt the pipeline uses is the latest `prompts/extract_posting.v*.md`.
2. Not every dev item in the manifest has a label yet -> "gate inactive: k/n dev items
   labeled", exit 0. Labeling is gradual, and a report over a half-labeled set is a
   moving target: every label batch would change the labels' sha256 and fail CI until
   someone re-ran `make eval`. A red CI during labeling would only teach people to ignore
   it. Only labels whose key is a dev manifest item count; stray ones are listed. Skips
   in the labeling tool are not saved, so a skipped item still counts as unlabeled.
   The holdout plays no part here.
3. Its dev report (`evals/reports/extraction.dev.<prompt>.v<N>.json`) must exist and
   its stamps must match the files on disk: the prompt file's sha256, the model in the
   prompt's frontmatter, the manifest's and the dev labels' sha256, and it must cover
   every dev label. This is the step that catches "edited a prompt without bumping its
   version" and "changed the prompt or the labels without re-running make eval".
4. Unless this prompt IS the baseline, the baseline's dev report must be just as fresh
   (same manifest and labels: re-running it is free, its outputs are cached), and no
   metric may show a clear regression against it (see report.py for the rule).
5. Absolute targets in `thresholds.toml` (DESIGN §6) block only once they are reached:
   a target blocks when the baseline's report meets it (D-044). A target no baseline has
   met yet is printed as "not reached yet" and doesn't fail the gate. Otherwise a
   baseline below its targets keeps CI red for weeks, which teaches people to ignore it.
   Promoting a version that meets a target as the new baseline turns that target into a
   floor for every later version.

Exit 1 with one line per problem on failure. The holdout is never read here.
"""

import sys
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from jobradar.evals import io, paths
from jobradar.evals.report import (
    Thresholds,
    check_regressions,
    check_thresholds,
    format_comparison,
    load_thresholds,
    read_report,
    report_path,
)
from jobradar.evals.schema import EvalReport
from jobradar.extract import PROMPT_NAME
from jobradar.prompts import Prompt, load_prompt

INACTIVE = "gate inactive"


@dataclass
class GateResult:
    active: bool
    failures: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)  # what passed, for the CI log

    @property
    def passed(self) -> bool:
        return not self.failures


def _prompt_path(prompt: Prompt) -> Path:
    return paths.PROMPTS / f"{prompt.name}.v{prompt.version}.md"


def stamp_problems(report: EvalReport, prompt: Prompt, n_labels: int) -> list[str]:
    """Why this report no longer describes the committed prompt, model, and golden set."""
    rerun = f'run `make eval ARGS="--prompt-version {prompt.version}"` and commit the report'
    problems = []
    if io.sha256_file(_prompt_path(prompt)) != report.prompt_sha256:
        problems.append(
            f"{prompt.name} v{prompt.version}: the prompt file changed since its report was "
            "made. A changed prompt needs a NEW version file (CLAUDE.md), then "
            f"`make eval`; if this edit is intended for v{prompt.version}, {rerun}"
        )
    if prompt.model != report.model:
        problems.append(
            f"{prompt.name} v{prompt.version}: report is for model {report.model!r}, the "
            f"prompt now says {prompt.model!r}; a model change is a version bump, then {rerun}"
        )
    if io.sha256_file(paths.MANIFEST) != report.manifest_sha256:
        problems.append(f"{prompt.name} v{prompt.version}: the manifest changed; {rerun}")
    if io.sha256_file(paths.labels_path("dev")) != report.labels_sha256:
        problems.append(f"{prompt.name} v{prompt.version}: the dev labels changed; {rerun}")
    if report.n_items != n_labels:
        problems.append(
            f"{prompt.name} v{prompt.version}: report scores {report.n_items} items but "
            f"there are {n_labels} dev labels (a --limit run?); {rerun}"
        )
    return problems


def _fresh_report(prompt: Prompt, n_labels: int, result: GateResult) -> EvalReport | None:
    path = report_path("dev", prompt.name, prompt.version)
    report = read_report(path)
    if report is None:
        result.failures.append(
            f"no dev report for {prompt.name} v{prompt.version} at {path}: run "
            f'`make eval ARGS="--prompt-version {prompt.version}"` and commit it'
        )
        return None
    problems = stamp_problems(report, prompt, n_labels)
    result.failures.extend(problems)
    return None if problems else report


def _inactive_reason(labels: Collection[str]) -> list[str] | None:
    """Lines explaining why the gate is inactive, or None once every dev item is labeled."""
    manifest = io.read_manifest()
    dev = {i.key for i in manifest.items if i.split == "dev"} if manifest else set()
    if not dev:
        return [f"{INACTIVE}: no golden set sampled yet"]
    done = len(dev & set(labels))
    lines = []
    if done < len(dev):
        lines.append(
            f"{INACTIVE}: {done}/{len(dev)} dev items labeled; "
            "activates when every dev item is labeled"
        )
    stray = sorted(set(labels) - dev)
    if stray and lines:
        lines.append(f"warning: {len(stray)} dev label(s) not in the manifest: {', '.join(stray)}")
    return lines or None


def run_gate() -> GateResult:
    prompt = load_prompt(PROMPT_NAME, prompts_dir=paths.PROMPTS)
    labels = io.read_labels("dev")
    inactive = _inactive_reason(labels)
    if inactive is not None:
        return GateResult(active=False, lines=inactive)
    result = GateResult(active=True)
    result.lines.append(f"gate: {prompt.name} v{prompt.version}, {len(labels)} dev labels")

    report = _fresh_report(prompt, len(labels), result)
    if report is None:
        return result  # thresholds on a stale report would mean nothing

    th = load_thresholds()
    base_name, base_version = th.baseline_ref()
    is_baseline = (base_name, base_version) == (prompt.name, prompt.version)
    if is_baseline:
        base = report
    else:
        base_prompt = load_prompt(base_name, base_version, prompts_dir=paths.PROMPTS)
        fresh = _fresh_report(base_prompt, len(labels), result)
        if fresh is None:
            return result
        base = fresh

    _check_targets(report, base, th, result)

    if is_baseline:
        result.lines.append(f"{prompt.name} v{prompt.version} is the baseline: no regressions")
        return result

    # Imported here: metrics pulls in the bootstrap, which nothing above needs.
    from jobradar.evals.metrics import compare

    checks = check_regressions(compare(base, report), th)
    result.lines.append(format_comparison(base, report, checks))
    result.failures.extend(c.message for c in checks if c.failed)
    return result


def _check_targets(
    report: EvalReport, base: EvalReport, th: Thresholds, result: GateResult
) -> None:
    """Absolute targets: a miss fails the gate only if the baseline meets that target."""
    reached = {c.metric for c in check_thresholds(base.metrics, th) if c.passed}
    base_ref = f"{base.prompt_name} v{base.prompt_version}"
    for check in check_thresholds(report.metrics, th):
        if check.passed:
            result.lines.append(check.message)
        elif check.metric in reached:
            result.failures.append(check.message)
        else:
            value = "missing" if check.value is None else f"{check.value:.3f}"
            sign = ">=" if check.bound == "min" else "<="
            result.lines.append(
                f"{check.metric} = {value}, target {sign} {check.threshold:g} not reached yet "
                f"(baseline {base_ref} doesn't meet it either); blocks once a baseline does"
            )


def main() -> int:
    result = run_gate()
    for line in result.lines:
        print(line)
    if not result.active:
        return 0
    if result.failures:
        print(f"\nEVAL GATE FAILED ({len(result.failures)} problem(s)):")
        for failure in result.failures:
            print(f"  - {failure}")
        return 1
    print("\neval gate passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
