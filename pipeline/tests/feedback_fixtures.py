"""A small synthetic world for the feedback and API tests: one board, postings with
extracted facts, two synthetic profiles and a re-ranked match run for the first one.

Everything is invented (CLAUDE.md: real resumes and profiles never go in fixtures);
the posting text is extract_fakes.PARAGRAPHS.
"""

from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb

from extract_fakes import Conn, good_facts, make_board, make_posting
from jobradar.facts import PostingFacts
from jobradar.profiles import MatchFilters, ProfileFacts, create_profile

EXTRACT_PROMPT = ("extract_posting", 2, "claude-haiku-test")
RERANK_PROMPT = ("rerank", 3, "gpt-test")
# The pay the card shows: what the ATS published, which differs from the model's range
# in good_facts (180-220k), so a test can tell which one a "salary is wrong" captured.
ATS_PAY: list[dict[str, Any]] = [
    {
        "location": "San Francisco, CA",
        "min": 190000,
        "max": 230000,
        "currency": "USD",
        "pay_type": "annual_base",
    }
]
SYNTHETIC_PROFILE = ProfileFacts(
    skills=["PY", "RAG"], tracks=["product"], seniority="senior", years_experience=6
)


@dataclass(frozen=True)
class World:
    alice: int  # profile ids
    bob: int
    posting: int  # in alice's run, re-ranked, with facts
    other: int  # in alice's run, stage-1 tail, no facts (extraction failed)
    outside: int  # has facts, in no run
    run: int  # alice's re-ranked (status ok) run


def add_facts(
    db: Conn,
    posting_id: int,
    facts: PostingFacts | None = None,
    *,
    content_hash: str,
    status: str = "ok",
) -> None:
    name, version, model = EXTRACT_PROMPT
    db.execute(
        """
        INSERT INTO posting_facts (posting_id, status, facts, display_salary, pay_source,
                                   content_hash, prompt_name, prompt_version, model)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            posting_id,
            status,
            Jsonb((facts or good_facts()).model_dump()) if status == "ok" else None,
            Jsonb(ATS_PAY if status == "ok" else []),
            "ats" if status == "ok" else "none",
            content_hash,
            name,
            version,
            model,
        ),
    )


def add_run(db: Conn, profile_id: int, postings: list[int], *, status: str = "ok") -> int:
    """A run whose first posting has a why-note; the rest are the stage-1 tail."""
    row = db.execute(
        "INSERT INTO match_runs (profile_id, candidates, passed_filters, reranked, status)"
        " VALUES (%s, 10, %s, %s, %s) RETURNING id",
        (profile_id, len(postings), 1 if status == "ok" else 0, status),
    ).fetchone()
    assert row is not None
    run_id: int = row[0]
    for rank, pid in enumerate(postings, start=1):
        first = rank == 1 and status == "ok"
        db.execute(
            """
            INSERT INTO matches (match_run_id, posting_id, stage1_rank, overlap_score,
                                 final_rank, why, why_evidence, skills_to_learn)
            VALUES (%s, %s, %s, 0.5, %s, %s, %s, %s)
            """,
            (
                run_id,
                pid,
                rank,
                rank,
                "Retrieval work in Python, which you have done." if first else None,
                [2] if first else [],
                ["EVALS"] if first else [],
            ),
        )
    name, version, model = RERANK_PROMPT
    db.execute(
        """
        INSERT INTO llm_runs (purpose, provider, model, prompt_name, prompt_version,
                              match_run_id, outcome)
        VALUES ('rerank', 'openai', %s, %s, %s, %s, %s)
        """,
        (model, name, version, run_id, "ok" if status == "ok" else "invalid"),
    )
    return run_id


def make_world(db: Conn) -> World:
    board = make_board(db)
    posting = make_posting(db, board, external_id="p1", content_hash="hash-p1")
    add_facts(db, posting, content_hash="hash-p1")
    other = make_posting(db, board, external_id="p2", content_hash="hash-p2")
    add_facts(db, other, content_hash="hash-p2", status="failed")
    outside = make_posting(db, board, external_id="p3", content_hash="hash-p3")
    add_facts(db, outside, content_hash="hash-p3")

    alice = create_profile(
        db, "alice", SYNTHETIC_PROFILE, MatchFilters(), resume_text="Synthetic resume."
    )
    bob = create_profile(db, "bob", SYNTHETIC_PROFILE, MatchFilters(), resume_text=None)
    run = add_run(db, alice, [posting, other])
    return World(alice=alice, bob=bob, posting=posting, other=other, outside=outside, run=run)
