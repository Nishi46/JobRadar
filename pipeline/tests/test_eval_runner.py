"""The extraction eval runner and the DB-free extraction core it shares with production.

Fake providers only: no test here can reach a real model. The one database test uses the
`db` fixture (rolled back) and skips without Postgres.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from eval_fixtures import KEY, eval_tree, gold, snapshot, write_golden_set  # noqa: F401
from extract_fakes import Conn, FakeProvider, bad_facts, good_facts, llm_result
from jobradar import tracing
from jobradar.evals import io, paths, runner
from jobradar.evals.report import load_thresholds, report_path
from jobradar.extract import CallUnavailable, NoHooks, extract_core
from jobradar.facts import PostingFacts
from jobradar.llm.base import LLMCall, LLMResult, Provider
from jobradar.prompts import load_prompt
from jobradar.validate import Issue, PayDecision

pytestmark = pytest.mark.usefixtures("eval_tree")


def factory(provider: FakeProvider) -> runner.ProviderFactory:
    def make(name: str) -> Provider:
        assert name == "anthropic"
        return provider

    return make


def no_calls(name: str) -> Provider:
    raise AssertionError("the provider must not be built on a fully cached run")


def quiet(_: str) -> None:
    return None


class Spy:
    """CallHooks that remember the order of events."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def after_call(
        self, attempt: int, call: LLMCall, result: LLMResult[PostingFacts], trace_id: str | None
    ) -> None:
        self.events.append(f"call{attempt}:{result.outcome}")

    def after_check(
        self, result: LLMResult[PostingFacts], issues: list[Issue], pay: PayDecision | None
    ) -> None:
        self.events.append(f"check:{len(issues)}")


# --- extract_core --------------------------------------------------------------------


def test_extract_core_needs_no_database() -> None:
    provider = FakeProvider([llm_result("ok", good_facts(), cost_usd=0.002)])
    prompt = load_prompt("extract_posting", prompts_dir=paths.PROMPTS)

    core = extract_core(
        provider, runner.snapshot_input(snapshot()), prompt, NoHooks(), purpose="eval_extract"
    )

    assert (core.status, core.attempts, core.issues, core.retry_reason) == ("ok", 1, [], None)
    assert core.facts == good_facts()
    assert core.pay is not None and core.pay.pay_source == "text"
    assert core.cost_usd == pytest.approx(0.002)
    (call,) = provider.calls
    assert call.purpose == "eval_extract"  # eval spend is never filed as production
    assert "[4] The base salary range" in call.user


def test_extract_core_hands_each_attempt_to_the_hooks_in_order() -> None:
    provider = FakeProvider([llm_result("ok", bad_facts()), llm_result("ok", good_facts())])
    prompt = load_prompt("extract_posting", prompts_dir=paths.PROMPTS)
    spy = Spy()

    core = extract_core(provider, runner.snapshot_input(snapshot()), prompt, spy)

    assert spy.events == ["call1:ok", "check:1", "call2:ok", "check:0"]
    assert (core.status, core.attempts, core.retry_reason) == ("ok", 2, "validation")


def test_extract_core_api_error_is_on_record_before_it_raises() -> None:
    provider = FakeProvider(
        [llm_result("api_error", error="529 overloaded", retryable=True, cost_usd=None)]
    )
    prompt = load_prompt("extract_posting", prompts_dir=paths.PROMPTS)
    spy = Spy()

    with pytest.raises(CallUnavailable) as exc:
        extract_core(provider, runner.snapshot_input(snapshot()), prompt, spy)

    assert spy.events == ["call1:api_error"]
    assert (exc.value.error, exc.value.retryable) == ("529 overloaded", True)


def test_a_list_shaped_ats_compensation_is_ignored_not_fatal() -> None:
    snap = snapshot().model_copy(update={"ats_compensation": [1, 2]})
    provider = FakeProvider([llm_result("ok", good_facts())])
    prompt = load_prompt("extract_posting", prompts_dir=paths.PROMPTS)

    core = extract_core(provider, runner.snapshot_input(snap), prompt)

    assert core.pay is not None and core.pay.pay_source == "text"


# --- run -----------------------------------------------------------------------------


def test_a_perfect_answer_scores_1_and_the_report_is_stamped() -> None:
    write_golden_set()
    provider = FakeProvider([llm_result("ok", good_facts(), cost_usd=0.003)])

    result = runner.run("dev", provider_factory=factory(provider), log=quiet)

    report = result.report
    assert (report.n_items, result.cache_hits, result.limited) == (1, 0, False)
    assert report.metrics["seniority_accuracy"].value == 1.0
    assert report.metrics["salary_range_precision"].value == 1.0
    assert report.metrics["extraction_failed_rate"].value == 0.0
    assert report.cost_usd == pytest.approx(0.003)
    assert result.spent_usd == pytest.approx(0.003)
    prompt_file = paths.PROMPTS / "extract_posting.v1.md"
    assert report.prompt_sha256 == io.sha256_file(prompt_file)
    assert report.model == load_prompt("extract_posting", prompts_dir=paths.PROMPTS).model
    assert report.manifest_sha256 == io.sha256_file(paths.MANIFEST)
    assert report.labels_sha256 == io.sha256_file(paths.labels_path("dev"))
    assert set(report.per_item) == {KEY}


def test_a_rerun_is_served_from_the_cache_without_building_a_provider() -> None:
    write_golden_set()
    first = runner.run(
        "dev",
        provider_factory=factory(FakeProvider([llm_result("ok", good_facts(), cost_usd=0.003)])),
        log=quiet,
    )

    again = runner.run("dev", provider_factory=no_calls, log=quiet)

    assert (again.cache_hits, again.spent_usd) == (1, 0.0)
    # The report's cost is what the outputs cost, so a warm cache doesn't make it "free".
    assert again.report.cost_usd == pytest.approx(0.003)
    assert again.report.metrics == first.report.metrics


def test_relabeling_rescores_from_the_cache() -> None:
    write_golden_set()
    runner.run("dev", provider_factory=factory(FakeProvider([llm_result("ok", good_facts())])))
    io.write_jsonl(paths.labels_path("dev"), [gold(seniority="staff_plus")])

    result = runner.run("dev", provider_factory=no_calls, log=quiet)

    assert result.report.metrics["seniority_accuracy"].value == 0.0


def test_editing_the_prompt_file_misses_the_cache_even_without_a_version_bump() -> None:
    write_golden_set()
    runner.run("dev", provider_factory=factory(FakeProvider([llm_result("ok", good_facts())])))
    prompt_file = paths.PROMPTS / "extract_posting.v1.md"
    prompt_file.write_text(prompt_file.read_text() + "\nOne more instruction.\n")
    provider = FakeProvider([llm_result("ok", good_facts())])

    result = runner.run("dev", provider_factory=factory(provider), log=quiet)

    assert (result.cache_hits, len(provider.calls)) == (0, 1)


def test_no_cache_calls_again_and_overwrites_the_entry() -> None:
    write_golden_set()
    runner.run("dev", provider_factory=factory(FakeProvider([llm_result("ok", good_facts())])))
    provider = FakeProvider([llm_result("ok", bad_facts()), llm_result("ok", bad_facts())])

    result = runner.run("dev", use_cache=False, provider_factory=factory(provider), log=quiet)

    assert len(provider.calls) == 2
    assert result.outcomes[KEY].status == "failed"
    later = runner.run("dev", provider_factory=no_calls, log=quiet)
    assert later.outcomes[KEY].status == "failed"  # the fresh outcome replaced the old one


def test_a_failed_extraction_is_scored_as_no_answer() -> None:
    write_golden_set()
    provider = FakeProvider([llm_result("refused", error="no")])

    result = runner.run("dev", provider_factory=factory(provider), log=quiet)

    assert result.outcomes[KEY].status == "failed"
    assert result.outcomes[KEY].issues[0].field == "refused"
    assert result.report.metrics["extraction_failed_rate"].value == 1.0
    assert result.report.metrics["seniority_accuracy"].value == 0.0


def test_stale_labels_refuse_to_run() -> None:
    write_golden_set([gold(content_hash="edited-since")])

    with pytest.raises(runner.StaleLabelsError, match="label hash"):
        runner.run("dev", provider_factory=no_calls, log=quiet)


def test_a_missing_snapshot_refuses_to_run() -> None:
    write_golden_set()
    io.write_jsonl(paths.SNAPSHOTS, [])

    with pytest.raises(runner.StaleLabelsError, match="golden-snapshot"):
        runner.run("dev", provider_factory=no_calls, log=quiet)


def test_an_outage_stops_the_run_and_keeps_what_finished() -> None:
    keys = [KEY, "greenhouse:examplo:2"]
    write_golden_set([gold(k) for k in keys], keys=keys)
    provider = FakeProvider(
        [llm_result("ok", good_facts()), llm_result("api_error", error="500", retryable=True)]
    )

    with pytest.raises(CallUnavailable):
        runner.run("dev", provider_factory=factory(provider), log=quiet)

    resumed = FakeProvider([llm_result("ok", good_facts())])
    result = runner.run("dev", provider_factory=factory(resumed), log=quiet)
    assert (result.cache_hits, len(resumed.calls)) == (1, 1)


def test_limit_is_a_smoke_run() -> None:
    keys = [KEY, "greenhouse:examplo:2"]
    write_golden_set([gold(k) for k in keys], keys=keys)
    provider = FakeProvider([llm_result("ok", good_facts())])

    result = runner.run("dev", limit=1, provider_factory=factory(provider), log=quiet)

    assert (result.report.n_items, result.limited) == (1, True)


def test_the_holdout_split_reads_only_holdout_labels() -> None:
    write_golden_set()  # dev labels only

    result = runner.run("holdout", provider_factory=no_calls, log=quiet)

    assert result.report.n_items == 0


# --- main ------------------------------------------------------------------------------


@pytest.fixture
def offline_main(monkeypatch: pytest.MonkeyPatch) -> list[FakeProvider]:
    """main() with no database, no tracing export, and a scripted provider."""
    providers: list[FakeProvider] = []

    def make_factory() -> runner.ProviderFactory:
        def make(name: str) -> Provider:
            return providers.pop(0)

        return make

    monkeypatch.setattr(runner, "_default_provider_factory", make_factory)
    monkeypatch.setattr(runner, "_connect_or_none", lambda: None)
    monkeypatch.setattr(tracing, "init_tracing", lambda: False)
    return providers


def test_main_writes_the_report_and_its_markdown(
    offline_main: list[FakeProvider], capsys: pytest.CaptureFixture[str]
) -> None:
    write_golden_set()
    offline_main.append(FakeProvider([llm_result("ok", good_facts())]))

    assert runner.main(["--split", "dev"]) == 0

    json_path = report_path("dev", "extract_posting", 1)
    data = json.loads(json_path.read_text())
    assert data["n_items"] == 1
    md = json_path.with_suffix(".md").read_text()
    assert "| seniority_accuracy | 1.000 |" in md
    out = capsys.readouterr().out
    assert "is the baseline; nothing to compare with" in out


def test_main_with_limit_does_not_write_the_report(offline_main: list[FakeProvider]) -> None:
    write_golden_set()
    offline_main.append(FakeProvider([llm_result("ok", good_facts())]))

    assert runner.main(["--split", "dev", "--limit", "1"]) == 0

    assert not report_path("dev", "extract_posting", 1).exists()


def test_main_holdout_prints_the_warning(
    offline_main: list[FakeProvider], capsys: pytest.CaptureFixture[str]
) -> None:
    write_golden_set()

    assert runner.main(["--split", "holdout"]) == 0

    assert "HOLDOUT RUN" in capsys.readouterr().out


def test_main_refuses_stale_labels(offline_main: list[FakeProvider]) -> None:
    write_golden_set([gold(content_hash="edited-since")])

    assert runner.main(["--split", "dev"]) == 1


def test_new_version_is_compared_with_the_baseline(
    offline_main: list[FakeProvider], capsys: pytest.CaptureFixture[str]
) -> None:
    write_golden_set()
    offline_main.append(FakeProvider([llm_result("ok", good_facts())]))
    assert runner.main(["--split", "dev"]) == 0  # v1, the baseline
    v1 = (paths.PROMPTS / "extract_posting.v1.md").read_text()
    (paths.PROMPTS / "extract_posting.v2.md").write_text(v1.replace("version: 1", "version: 2"))
    wrong = good_facts().model_copy(
        update={"seniority": good_facts().seniority.model_copy(update={"value": "mid"})}
    )
    offline_main.append(FakeProvider([llm_result("ok", wrong)]))
    capsys.readouterr()

    assert runner.main(["--split", "dev"]) == 0

    out = capsys.readouterr().out
    assert "extract_posting v2 vs baseline extract_posting v1" in out
    # With ONE posting every resample is that posting, so the interval collapses to
    # [-1, -1] and the drop counts as clear. Tiny golden sets give overconfident diffs.
    line = next(x for x in out.splitlines() if x.startswith("seniority_accuracy"))
    assert "-1.000" in line and "REGRESSION" in line
    assert load_thresholds().baseline_ref() == ("extract_posting", 1)


# --- recording -------------------------------------------------------------------------


def test_eval_calls_are_recorded_as_eval_extract(db: Conn, empty_tables: None) -> None:
    write_golden_set()
    provider = FakeProvider([llm_result("ok", bad_facts()), llm_result("ok", good_facts())])

    runner.run("dev", provider_factory=factory(provider), conn=db, log=quiet)

    rows: list[Any] = db.execute(
        "SELECT purpose, attempt, outcome, posting_id FROM llm_runs ORDER BY id"
    ).fetchall()
    # No such posting in this database: the run is still recorded, without a posting id.
    assert [tuple(r) for r in rows] == [
        ("eval_extract", 1, "invalid", None),
        ("eval_extract", 2, "ok", None),
    ]


def test_cache_files_live_under_the_prompt_version(tmp_path: Path) -> None:
    write_golden_set()
    runner.run("dev", provider_factory=factory(FakeProvider([llm_result("ok", good_facts())])))

    files = list((paths.CACHE / "extract_posting.v1").glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["key"] == KEY
