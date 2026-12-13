# Extraction eval: extract_posting v5 (holdout)

- model: `claude-haiku-5-5`
- items: 40
- cost of the outputs scored: $0.0382
- created: 2026-12-13 22:04 UTC
- prompt sha256: `c8e9e648c43a`, manifest sha256: `4dc1013aa01a`, labels sha256: `ba6a50398c90`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 1.000 | [0.794, 1.000] | 16 | - | - |
| ats_salary_range_recall | 0.067 | [0.000, 0.200] | 15 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.088] | 40 | - | - |
| invented_salary_rate | 0.000 | [0.000, 0.123] | 28 | <= 0 | pass |
| locations_f1 | 0.957 | [0.901, 1.000] | 39 | - | - |
| preferred_skill_precision | 0.643 | [0.500, 0.800] | 24 | - | - |
| preferred_skill_recall | 0.474 | [0.333, 0.620] | 28 | - | - |
| remote_accuracy | 1.000 | [0.910, 1.000] | 39 | >= 0.95 | pass |
| required_skill_precision | 0.830 | [0.750, 0.898] | 38 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.721 | [0.641, 0.797] | 38 | >= 0.75 | **FAIL** |
| salary_range_precision | 1.000 | [1.000, 1.000] | 11 | >= 0.95 | pass |
| salary_range_recall | 1.000 | [1.000, 1.000] | 11 | >= 0.95 | pass |
| seniority_accuracy | 1.000 | [0.907, 1.000] | 38 | >= 0.85 | pass |
| track_jaccard | 0.968 | [0.919, 1.000] | 31 | - | - |
| unknown_rate_remote | 0.000 | [0.000, 0.109] | 32 | - | - |
| unknown_rate_seniority | 0.000 | [0.000, 0.128] | 27 | - | - |
| unknown_rate_track | 0.000 | [0.000, 0.119] | 29 | - | - |
| visa_accuracy | 1.000 | [0.912, 1.000] | 40 | - | - |
| years_min_accuracy | 1.000 | [0.910, 1.000] | 39 | - | - |
