# Extraction eval: extract_posting v2 (dev)

- model: `claude-haiku-5-5`
- items: 160
- cost of the outputs scored: $0.1441
- created: 2026-12-10 18:11 UTC
- prompt sha256: `02b9a82d56ba`, manifest sha256: `4dc1013aa01a`, labels sha256: `bfef84d61335`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 0.884 | [0.749, 0.961] | 43 | - | - |
| ats_salary_range_recall | 0.113 | [0.036, 0.208] | 50 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.023] | 160 | - | - |
| invented_salary_rate | 0.011 | [0.000, 0.058] | 93 | <= 0 | **FAIL** |
| locations_f1 | 0.960 | [0.934, 0.983] | 159 | - | - |
| preferred_skill_precision | 0.678 | [0.599, 0.746] | 83 | - | - |
| preferred_skill_recall | 0.645 | [0.567, 0.720] | 83 | - | - |
| remote_accuracy | 0.963 | [0.920, 0.986] | 160 | >= 0.95 | pass |
| required_skill_precision | 0.791 | [0.755, 0.823] | 153 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.826 | [0.791, 0.859] | 148 | >= 0.75 | pass |
| salary_range_precision | 0.852 | [0.756, 0.937] | 57 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.885 | [0.795, 0.961] | 56 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.918 | [0.863, 0.955] | 158 | >= 0.85 | pass |
| track_jaccard | 0.858 | [0.811, 0.901] | 160 | - | - |
| unknown_rate_remote | 0.000 | [0.000, 0.028] | 128 | - | - |
| unknown_rate_seniority | 0.009 | [0.000, 0.047] | 115 | - | - |
| unknown_rate_track | 0.000 | [0.000, 0.023] | 156 | - | - |
| visa_accuracy | 0.994 | [0.965, 1.000] | 158 | - | - |
| years_min_accuracy | 0.981 | [0.944, 0.996] | 155 | - | - |
