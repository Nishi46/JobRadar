# Extraction eval: extract_posting v5 (dev)

- model: `claude-haiku-5-5`
- items: 160
- cost of the outputs scored: $0.1428
- created: 2026-12-10 21:19 UTC
- prompt sha256: `c8e9e648c43a`, manifest sha256: `4dc1013aa01a`, labels sha256: `bfef84d61335`

Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is
TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.

| metric | value | 95% CI | n | threshold | pass/fail |
|---|---|---|---|---|---|
| ats_remote_accuracy | 0.953 | [0.842, 0.994] | 43 | - | - |
| ats_salary_range_recall | 0.113 | [0.036, 0.208] | 50 | - | - |
| extraction_failed_rate | 0.000 | [0.000, 0.023] | 160 | - | - |
| invented_salary_rate | 0.000 | [0.000, 0.039] | 93 | <= 0 | pass |
| locations_f1 | 0.954 | [0.926, 0.979] | 159 | - | - |
| preferred_skill_precision | 0.645 | [0.569, 0.723] | 91 | - | - |
| preferred_skill_recall | 0.596 | [0.520, 0.667] | 83 | - | - |
| remote_accuracy | 0.969 | [0.929, 0.990] | 160 | >= 0.95 | pass |
| required_skill_precision | 0.818 | [0.784, 0.851] | 153 | >= 0.85 | **FAIL** |
| required_skill_recall | 0.760 | [0.726, 0.794] | 148 | >= 0.75 | pass |
| salary_range_precision | 0.899 | [0.835, 0.960] | 56 | >= 0.95 | **FAIL** |
| salary_range_recall | 0.910 | [0.841, 0.964] | 56 | >= 0.95 | **FAIL** |
| seniority_accuracy | 0.930 | [0.879, 0.965] | 158 | >= 0.85 | pass |
| track_jaccard | 0.845 | [0.794, 0.894] | 160 | - | - |
| unknown_rate_remote | 0.000 | [0.000, 0.028] | 128 | - | - |
| unknown_rate_seniority | 0.000 | [0.000, 0.032] | 115 | - | - |
| unknown_rate_track | 0.000 | [0.000, 0.023] | 156 | - | - |
| visa_accuracy | 0.994 | [0.965, 1.000] | 158 | - | - |
| years_min_accuracy | 0.987 | [0.954, 0.998] | 155 | - | - |
