"""error_analysis: field-by-field error kinds, and the grouped Markdown it writes."""

import pytest

from eval_fixtures import KEY, eval_tree, gold, write_golden_set  # noqa: F401
from extract_fakes import FakeProvider, good_facts, llm_result
from jobradar.evals import error_analysis, paths, runner
from jobradar.facts import PostingFacts, SalaryField, SalaryRange, SkillCite
from jobradar.llm.base import Provider

pytestmark = pytest.mark.usefixtures("eval_tree")


def kinds(pred: PostingFacts | None, **gold_changes: object) -> set[tuple[str, str]]:
    errors = error_analysis.field_errors(
        KEY, pred, gold().model_copy(update=gold_changes), ["refused: no"]
    )
    return {(e.field, e.kind) for e in errors}


def with_(facts: PostingFacts, field: str, **value: object) -> PostingFacts:
    return facts.model_copy(update={field: getattr(facts, field).model_copy(update=value)})


def test_a_perfect_answer_has_no_errors() -> None:
    assert kinds(good_facts()) == set()


def test_a_failed_extraction_is_one_error_not_nine() -> None:
    assert kinds(None) == {("extraction", "extraction failed")}


def test_unknown_where_the_label_knows_is_its_own_kind() -> None:
    pred = with_(good_facts(), "seniority", value="unknown")
    assert kinds(pred) == {("seniority", "unknown when known")}
    assert kinds(with_(good_facts(), "seniority", value="mid")) == {("seniority", "wrong value")}
    assert kinds(with_(good_facts(), "track", value=["unknown"])) == {
        ("track", "unknown when known")
    }


def test_skills_split_into_missed_and_extra() -> None:
    pred = good_facts().model_copy(
        update={
            "required_skills": [SkillCite(code="PY", evidence=2), SkillCite(code="K8S", evidence=3)]
        }
    )
    assert kinds(pred) == {("required_skills", "missed skill"), ("required_skills", "extra skill")}


def test_pay_on_a_posting_without_pay_is_invented() -> None:
    assert kinds(good_facts(), salary_ranges=[]) == {("salary_ranges", "invented pay")}


def test_a_range_off_by_more_than_the_tolerance_is_wrong() -> None:
    off = SalaryRange(
        location="San Francisco, CA", min=180000, max=240000, currency="USD", pay_type="annual_base"
    )
    pred = good_facts().model_copy(update={"salary": SalaryField(ranges=[off], evidence=4)})
    assert kinds(pred) == {("salary_ranges", "wrong range")}


def test_unsure_fields_are_skipped() -> None:
    pred = with_(good_facts(), "seniority", value="mid")
    assert kinds(pred, unsure=["seniority"]) == set()


def test_locations_compare_normalized() -> None:
    pred = with_(good_facts(), "locations", value=["san francisco,  CA"])
    assert kinds(pred) == set()


def test_analyze_writes_grouped_markdown_with_cited_text_to_private() -> None:
    write_golden_set([gold(seniority="staff_plus")])
    provider = FakeProvider([llm_result("ok", good_facts())])

    def make(name: str) -> Provider:
        return provider

    runner.run("dev", provider_factory=make, log=lambda _: None)

    path, n = error_analysis.analyze()

    assert n == 1
    assert path == str(paths.PRIVATE / "error_analysis.extract_posting.v1.md")
    md = (paths.PRIVATE / "error_analysis.extract_posting.v1.md").read_text()
    assert "| seniority | wrong value | 1 |" in md
    assert "## seniority: wrong value (1)" in md
    assert "- gold: staff_plus" in md and "- pred: senior" in md
    assert "[3] You have 5+ years of experience" in md  # the paragraph it cited


def test_items_missing_from_the_cache_are_listed_not_scored() -> None:
    write_golden_set()

    path, n = error_analysis.analyze()

    assert n == 0
    with open(path) as f:
        assert "Not in the cache (run `make eval` first): " + KEY in f.read()
