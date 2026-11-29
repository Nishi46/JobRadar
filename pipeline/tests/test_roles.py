"""Which postings are internships (roles.is_internship), shared by the golden-set sampler
and matching (docs/LABELING.md decision 2)."""

import pytest

from jobradar.roles import is_internship


@pytest.mark.parametrize(
    ("title", "excluded"),
    [
        ("Software Engineering Intern", True),
        ("Research Intern", True),
        ("AI Engineer Intern - Fury Team (Summer 2027)", True),
        ("Fullstack Engineering Internship, Product Team", True),
        ("Interns: Applied AI", True),
        ("Co-op, Software, Applied AI Platform Engineer", True),
        ("Coop Engineer", True),
        ("Werkstudent:in Data Annotation", True),
        ("Engineer, Internal Tools & AI Automation", False),
        ("International Expansion Lead", False),
        ("New Grad Software Engineer", False),  # new grad is junior, not excluded
        ("Senior Software Engineer", False),
    ],
)
def test_internship_titles(title: str, excluded: bool) -> None:
    assert is_internship(title) is excluded
