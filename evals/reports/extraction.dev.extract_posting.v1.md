# Extraction eval: extract_posting v1 (dev)

- model: `claude-haiku-5-5`
- items: 160
- cost of the outputs scored: $0.1115
- created: 2026-12-10 17:43 UTC
- prompt sha256: `f89816818044`, manifest sha256: `4dc1013aa01a`, labels sha256: `bfef84d61335`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 1.000 | [0.918, 1.000] | 43 | - | - |
| ats_salary_range_recall | 0.132 | [0.053, 0.232] | 50 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.023] | 160 | - | - |
| invented_salary_rate | 0.011 | [0.000, 0.058] | 93 | <= 0 | **FAIL** |
| locations_f1 | 0.899 | [0.861, 0.936] | 159 | - | - |
| preferred_skill_precision | 0.717 | [0.621, 0.802] | 62 | - | - |
| preferred_skill_recall | 0.470 | [0.395, 0.543] | 83 | - | - |
| remote_accuracy | 0.919 | [0.865, 0.956] | 160 | >= 0.95 | **FAIL** |
| required_skill_precision | 0.813 | [0.779, 0.847] | 138 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.645 | [0.598, 0.688] | 148 | >= 0.75 | **FAIL** |
| salary_range_precision | 0.805 | [0.709, 0.892] | 56 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.795 | [0.679, 0.895] | 56 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.842 | [0.775, 0.895] | 158 | >= 0.85 | **FAIL** |
| track_jaccard | 0.838 | [0.785, 0.884] | 160 | - | - |
| unknown_rate_remote | 0.023 | [0.005, 0.067] | 128 | - | - |
| unknown_rate_seniority | 0.200 | [0.131, 0.285] | 115 | - | - |
| unknown_rate_track | 0.006 | [0.000, 0.035] | 156 | - | - |
| visa_accuracy | 0.962 | [0.919, 0.986] | 158 | - | - |
| years_min_accuracy | 0.974 | [0.935, 0.993] | 155 | - | - |
