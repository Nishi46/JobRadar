"""The CI eval gate: inactive until the dev split is fully labeled, and every way a report
can go stale or fail.

Reports are produced by the real runner with a fake provider, so the stamps the gate
checks are the ones `make eval` really writes.
"""

from collections.abc import Callable

import pytest

from eval_fixtures import eval_tree, gold, item, write_golden_set  # noqa: F401
from extract_fakes import FakeProvider, good_facts, llm_result
from jobradar.evals import gate, io, paths, runner
from jobradar.evals.report import load_thresholds, write_report
from jobradar.facts import PostingFacts, SalaryField
from jobradar.llm.base import Provider

pytestmark = pytest.mark.usefixtures("eval_tree")


def keys(pairs: int) -> list[str]:
    # Single-digit ids, so sorted order (the runner's call order) is numeric order.
    return [f"greenhouse:examplo:{i}" for i in range(1, 2 * pairs + 1)]


def has_pay(key: str) -> bool:
    return int(key.rsplit(":", 1)[1]) % 2 == 1


def golden(pairs: int = 1) -> list[str]:
    """`pairs` postings stating pay and `pairs` stating none. The no-pay ones matter: the
    invented-salary rate is only defined over postings with no pay, and the gate fails a
    thresholded metric with nothing to measure."""
    ks = keys(pairs)
    write_golden_set([gold(k) if has_pay(k) else gold(k, salary_ranges=[]) for k in ks], keys=ks)
    return ks


def no_pay(facts: PostingFacts) -> PostingFacts:
    return facts.model_copy(update={"salary": SalaryField(ranges=[], evidence=None)})


def answers(ks: list[str], make: Callable[[], PostingFacts] = good_facts) -> list[PostingFacts]:
    """One answer per key, in call order: pay where the label has pay, none elsewhere."""
    return [make() if has_pay(k) else no_pay(make()) for k in ks]


def evaluate(facts: list[PostingFacts], *, version: int | None = None) -> None:
    """`make eval` with a scripted provider: one answer per uncached labeled posting."""
    provider = FakeProvider([llm_result("ok", f) for f in facts])

    def make(name: str) -> Provider:
        return provider

    result = runner.run("dev", prompt_version=version, provider_factory=make, log=lambda _: None)
    write_report(result.report, load_thresholds())


def add_version_2() -> None:
    v1 = (paths.PROMPTS / "extract_posting.v1.md").read_text()
    (paths.PROMPTS / "extract_posting.v2.md").write_text(v1.replace("version: 1", "version: 2"))


def wrong_seniority() -> PostingFacts:
    facts = good_facts()
    return facts.model_copy(
        update={"seniority": facts.seniority.model_copy(update={"value": "mid"})}
    )


def test_no_labels_means_inactive_and_exit_0(capsys: pytest.CaptureFixture[str]) -> None:
    assert gate.main() == 0
    assert gate.INACTIVE in capsys.readouterr().out


def test_an_empty_labels_file_is_also_inactive() -> None:
    write_golden_set([])
    assert gate.run_gate().active is False


def test_partial_labels_are_inactive_with_a_count(capsys: pytest.CaptureFixture[str]) -> None:
    ks = keys(2)
    write_golden_set([gold(ks[0])], keys=ks)

    assert gate.main() == 0
    out = capsys.readouterr().out
    assert "gate inactive: 1/4 dev items labeled" in out
    assert "activates when every dev item is labeled" in out


def test_holdout_items_do_not_count_toward_activation() -> None:
    ks = keys(1)
    write_golden_set([gold(k) for k in ks], keys=ks)
    manifest = io.read_manifest()
    assert manifest is not None
    holdout = item("greenhouse:examplo:9", split="holdout")
    io.write_manifest(manifest.model_copy(update={"items": [*manifest.items, holdout]}))

    assert gate.run_gate().active


def test_a_stray_label_neither_activates_the_gate_nor_hides() -> None:
    # A label whose key is not a dev manifest item is not progress; the gate says so.
    ks = keys(1)
    write_golden_set([gold(ks[0]), gold("greenhouse:examplo:9")], keys=ks)

    result = gate.run_gate()

    assert not result.active
    assert any("1/2 dev items labeled" in line for line in result.lines)
    assert any("greenhouse:examplo:9" in line for line in result.lines)


def test_labels_without_a_report_fail() -> None:
    # Every dev item labeled (golden() labels all of them): the gate is active.
    golden()

    result = gate.run_gate()

    assert result.active and not result.passed
    assert "no dev report for extract_posting v1" in result.failures[0]
    assert gate.main() == 1


def test_a_fresh_passing_report_passes(capsys: pytest.CaptureFixture[str]) -> None:
    evaluate(answers(golden()))

    assert gate.main() == 0
    out = capsys.readouterr().out
    assert "is the baseline" in out and "eval gate passed" in out


def test_editing_the_prompt_without_a_version_bump_fails() -> None:
    evaluate(answers(golden()))
    prompt = paths.PROMPTS / "extract_posting.v1.md"
    prompt.write_text(prompt.read_text() + "\nA sneaky extra rule.\n")

    result = gate.run_gate()

    assert len(result.failures) == 1
    assert "prompt file changed" in result.failures[0]
    assert "NEW version file" in result.failures[0]


def test_changing_the_model_fails() -> None:
    evaluate(answers(golden()))
    prompt = paths.PROMPTS / "extract_posting.v1.md"
    text = prompt.read_text()
    model_line = next(line for line in text.splitlines() if line.startswith("model:"))
    prompt.write_text(text.replace(model_line, "model: some-other-model"))

    failures = gate.run_gate().failures

    assert any("some-other-model" in f for f in failures)


def test_changed_labels_or_manifest_fail_until_eval_is_rerun() -> None:
    evaluate(answers(golden()))
    labels = io.read_labels("dev")
    relabeled = [lb.model_copy(update={"notes": "relabeled"}) for lb in labels.values()]
    io.write_jsonl(paths.labels_path("dev"), relabeled)

    failures = gate.run_gate().failures
    assert any("dev labels changed" in f for f in failures)

    evaluate([])  # served from the cache: re-stamping after a relabel costs nothing
    assert gate.run_gate().passed


def test_a_limited_report_does_not_count() -> None:
    ks = golden()
    provider = FakeProvider([llm_result("ok", f) for f in answers(ks)[:1]])

    def make(name: str) -> Provider:
        return provider

    result = runner.run("dev", limit=1, provider_factory=make, log=lambda _: None)
    write_report(result.report, load_thresholds())  # as if someone forced it

    failures = gate.run_gate().failures
    assert any("scores 1 items but there are 2 dev labels" in f for f in failures)


def test_a_target_the_baseline_never_reached_is_shown_but_does_not_block() -> None:
    # v1 is the baseline and misses the seniority target (D-044): reported, not a failure.
    evaluate(answers(golden(), wrong_seniority))

    result = gate.run_gate()

    assert result.failures == []
    assert any(
        line.startswith("seniority_accuracy = 0.000, target >= 0.85 not reached yet")
        for line in result.lines
    )


def test_a_target_the_baseline_reached_blocks_later_versions() -> None:
    ks = golden(3)
    evaluate(answers(ks), version=1)  # v1 meets the seniority target
    add_version_2()
    evaluate(answers(ks, wrong_seniority), version=2)

    failures = gate.run_gate().failures

    assert "seniority_accuracy = 0.000, needs >= 0.85: FAIL" in failures


def test_a_new_version_still_below_an_unreached_target_passes() -> None:
    # Neither version reaches the target and v2 is no worse: nothing to block on.
    ks = golden(3)
    evaluate(answers(ks, wrong_seniority), version=1)
    add_version_2()
    evaluate(answers(ks, wrong_seniority), version=2)

    result = gate.run_gate()

    assert result.failures == []
    assert any("not reached yet" in line for line in result.lines)


def test_a_new_version_needs_a_fresh_baseline_report() -> None:
    ks = golden()
    add_version_2()
    evaluate(answers(ks), version=2)

    failures = gate.run_gate().failures

    assert any("no dev report for extract_posting v1" in f for f in failures)


def test_a_clear_regression_against_the_baseline_fails() -> None:
    # Six postings, all right under v1; v2 gets seniority wrong on all of them. Seniority
    # is then far below 0.85 too, so both rules fire; the regression is what we check.
    ks = golden(3)
    evaluate(answers(ks), version=1)
    add_version_2()
    evaluate(answers(ks, wrong_seniority), version=2)

    failures = gate.run_gate().failures

    assert any(f.startswith("seniority_accuracy: -1.000") and "FAIL" in f for f in failures)


def test_an_unchanged_new_version_passes(capsys: pytest.CaptureFixture[str]) -> None:
    ks = golden(3)
    evaluate(answers(ks), version=1)
    add_version_2()
    evaluate(answers(ks), version=2)

    assert gate.main() == 0
    assert "extract_posting v2 vs baseline extract_posting v1" in capsys.readouterr().out


def test_the_gate_never_reads_the_holdout(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluate(answers(golden()))
    read = io.read_labels

    def guarded(split: str) -> object:
        assert split == "dev", "the gate must never read holdout labels"
        return read(split)  # type: ignore[arg-type]

    monkeypatch.setattr(io, "read_labels", guarded)
    assert gate.run_gate().passed


def test_the_gate_needs_no_database_or_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluate(answers(golden()))
    for var in ("DATABASE_URL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    assert gate.run_gate().passed
