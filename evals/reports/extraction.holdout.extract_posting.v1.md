# Extraction eval: extract_posting v1 (holdout)

- model: `claude-haiku-5-5`
- items: 40
- cost of the outputs scored: $0.0299
- created: 2026-12-13 22:08 UTC
- prompt sha256: `f89816818044`, manifest sha256: `4dc1013aa01a`, labels sha256: `ba6a50398c90`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 1.000 | [0.794, 1.000] | 16 | - | - |
| ats_salary_range_recall | 0.067 | [0.000, 0.200] | 15 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.088] | 40 | - | - |
| invented_salary_rate | 0.000 | [0.000, 0.123] | 28 | <= 0 | pass |
| locations_f1 | 0.948 | [0.880, 1.000] | 39 | - | - |
| preferred_skill_precision | 0.606 | [0.429, 0.778] | 21 | - | - |
| preferred_skill_recall | 0.351 | [0.203, 0.518] | 28 | - | - |
| remote_accuracy | 0.897 | [0.758, 0.971] | 39 | >= 0.95 | **FAIL** |
| required_skill_precision | 0.851 | [0.779, 0.914] | 36 | >= 0.85 | pass |
| required_skill_recall | 0.656 | [0.586, 0.717] | 38 | >= 0.75 | **FAIL** |
| salary_range_precision | 0.938 | [0.786, 1.000] | 11 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.938 | [0.786, 1.000] | 11 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.868 | [0.719, 0.956] | 38 | >= 0.85 | pass |
| track_jaccard | 0.871 | [0.742, 0.968] | 31 | - | - |
| unknown_rate_remote | 0.031 | [0.001, 0.162] | 32 | - | - |
| unknown_rate_seniority | 0.111 | [0.024, 0.292] | 27 | - | - |
| unknown_rate_track | 0.000 | [0.000, 0.119] | 29 | - | - |
| visa_accuracy | 0.975 | [0.868, 0.999] | 40 | - | - |
| years_min_accuracy | 1.000 | [0.910, 1.000] | 39 | - | - |
