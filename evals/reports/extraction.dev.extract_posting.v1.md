# Extraction eval: extract_posting v1 (dev)

- model: `claude-haiku-5-5`
- items: 160
- cost of the outputs scored: $0.1115
- created: 2026-12-10 17:13 UTC
- prompt sha256: `f89816818044`, manifest sha256: `4dc1013aa01a`, labels sha256: `942f6ffc1078`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 1.000 | [0.918, 1.000] | 43 | - | - |
| ats_salary_range_recall | 0.132 | [0.053, 0.232] | 50 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.023] | 160 | - | - |
| invented_salary_rate | 0.011 | [0.000, 0.058] | 93 | <= 0 | **FAIL** |
| locations_f1 | 0.864 | [0.818, 0.906] | 159 | - | - |
| preferred_skill_precision | 0.550 | [0.423, 0.667] | 62 | - | - |
| preferred_skill_recall | 0.446 | [0.362, 0.528] | 70 | - | - |
| remote_accuracy | 0.863 | [0.799, 0.912] | 160 | >= 0.95 | **FAIL** |
| required_skill_precision | 0.716 | [0.655, 0.770] | 138 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.602 | [0.546, 0.653] | 148 | >= 0.75 | **FAIL** |
| salary_range_precision | 0.779 | [0.680, 0.866] | 56 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.800 | [0.680, 0.904] | 56 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.791 | [0.719, 0.852] | 158 | >= 0.85 | **FAIL** |
| track_jaccard | 0.794 | [0.738, 0.849] | 160 | - | - |
| unknown_rate_remote | 0.038 | [0.013, 0.087] | 130 | - | - |
| unknown_rate_seniority | 0.220 | [0.149, 0.306] | 118 | - | - |
| unknown_rate_track | 0.006 | [0.000, 0.035] | 156 | - | - |
| visa_accuracy | 0.873 | [0.811, 0.921] | 158 | - | - |
| years_min_accuracy | 0.968 | [0.926, 0.989] | 155 | - | - |
