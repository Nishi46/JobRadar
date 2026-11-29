"""Kinds of roles the product deliberately leaves out, decided from the posting title.

Internships are not roles AI Job Radar is for (docs/LABELING.md, decision 2, D-033):
they are dropped from the golden set (evals/sample.py) and from every match feed
(match.stage1), whatever a profile's filters say. Co-ops and German "Werkstudent" roles
are internships under another name.

Whole words only, so "Internal Tools" and "International" are not internships. New grad
roles are NOT excluded: they are ordinary `junior` roles.
"""

import re

_INTERNSHIP_TITLE = re.compile(
    r"\b(?:interns?|internships?|co-?ops?|werkstudent\w*)\b",
    re.IGNORECASE,
)


def is_internship(title: str) -> bool:
    return _INTERNSHIP_TITLE.search(title) is not None
