# Extraction eval: extract_posting v3 (dev)

- model: `claude-haiku-5-5`
- items: 160
- cost of the outputs scored: $0.1458
- created: 2026-12-10 18:35 UTC
- prompt sha256: `396ae7368be7`, manifest sha256: `4dc1013aa01a`, labels sha256: `bfef84d61335`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 0.930 | [0.809, 0.985] | 43 | - | - |
| ats_salary_range_recall | 0.113 | [0.036, 0.208] | 50 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.023] | 160 | - | - |
| invented_salary_rate | 0.011 | [0.000, 0.058] | 93 | <= 0 | **FAIL** |
| locations_f1 | 0.954 | [0.928, 0.975] | 159 | - | - |
| preferred_skill_precision | 0.701 | [0.626, 0.777] | 83 | - | - |
| preferred_skill_recall | 0.628 | [0.565, 0.692] | 83 | - | - |
| remote_accuracy | 0.988 | [0.956, 0.998] | 160 | >= 0.95 | pass |
| required_skill_precision | 0.773 | [0.741, 0.805] | 154 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.813 | [0.782, 0.842] | 148 | >= 0.75 | pass |
| salary_range_precision | 0.887 | [0.817, 0.951] | 57 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.910 | [0.848, 0.966] | 56 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.943 | [0.895, 0.974] | 158 | >= 0.85 | pass |
| track_jaccard | 0.870 | [0.823, 0.914] | 160 | - | - |
| unknown_rate_remote | 0.000 | [0.000, 0.028] | 128 | - | - |
| unknown_rate_seniority | 0.009 | [0.000, 0.047] | 115 | - | - |
| unknown_rate_track | 0.000 | [0.000, 0.023] | 156 | - | - |
| visa_accuracy | 1.000 | [0.977, 1.000] | 158 | - | - |
| years_min_accuracy | 0.987 | [0.954, 0.998] | 155 | - | - |
