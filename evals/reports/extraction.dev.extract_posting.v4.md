# Extraction eval: extract_posting v4 (dev)

- model: `claude-haiku-5-5`
- items: 160
- cost of the outputs scored: $0.1425
- created: 2026-12-10 19:00 UTC
- prompt sha256: `d4fa20f38cca`, manifest sha256: `4dc1013aa01a`, labels sha256: `bfef84d61335`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 0.953 | [0.842, 0.994] | 43 | - | - |
| ats_salary_range_recall | 0.113 | [0.036, 0.208] | 50 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.023] | 160 | - | - |
| invented_salary_rate | 0.011 | [0.000, 0.058] | 93 | <= 0 | **FAIL** |
| locations_f1 | 0.948 | [0.919, 0.973] | 159 | - | - |
| preferred_skill_precision | 0.673 | [0.593, 0.748] | 81 | - | - |
| preferred_skill_recall | 0.628 | [0.556, 0.700] | 83 | - | - |
| remote_accuracy | 0.956 | [0.912, 0.982] | 160 | >= 0.95 | pass |
| required_skill_precision | 0.831 | [0.802, 0.859] | 153 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.783 | [0.749, 0.817] | 148 | >= 0.75 | pass |
| salary_range_precision | 0.877 | [0.802, 0.947] | 57 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.910 | [0.847, 0.963] | 56 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.918 | [0.863, 0.955] | 158 | >= 0.85 | pass |
| track_jaccard | 0.872 | [0.827, 0.915] | 160 | - | - |
| unknown_rate_remote | 0.008 | [0.000, 0.043] | 128 | - | - |
| unknown_rate_seniority | 0.026 | [0.005, 0.074] | 115 | - | - |
| unknown_rate_track | 0.000 | [0.000, 0.023] | 156 | - | - |
| visa_accuracy | 0.994 | [0.965, 1.000] | 158 | - | - |
| years_min_accuracy | 0.987 | [0.954, 0.998] | 155 | - | - |
