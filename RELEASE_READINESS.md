# bagstrata 0.1.0 release readiness

Local validation passed on Linux x86-64 on 2026-12-21. Publication is pending.

## Evidence

| Isolated CPython | Tests passed | Ruff lint and format |
|---|---:|---|
| 3.9.25 | 85 | Pass |
| 3.10.21 | 85 | Pass |
| 3.11.16 | 85 | Pass |
| 3.12.14 | 85 | Pass |
| 3.13.15 | 85 | Pass |

The wheel and source distribution passed strict Twine checks. A separate
Python 3.12 environment installed the wheel without dependencies. The demo,
HTML report and comparison ran successfully. The clean run returned 0 and
the faulty run returned 1 with the same profile. Chromium rendered the
synthetic dashboard shown in the README.

## Architecture review

- Readers stream samples. Numeric filename ties now resolve deterministically.
  MCAP rejects reserved schema ID zero and conflicting schema names or channel
  mappings. It accepts repeated matching definitions. It does not validate
  every schema byte or summary record.
- Detectors operate on per-topic traces in input order. Gap, age and sync
  thresholds now respect exact whole-nanosecond boundaries. Sync violations
  retain their count and time bounds without a separate list of timestamps.
- Percentile calculations sort temporary lists in place. Analysis still holds
  samples and findings in memory. No maximum production workload has been
  established. Test representative recording sizes before deployment.
- The screenshot uses only synthetic data. Keep recordings, exports, local
  profiles and generated reports out of commits. Review staged paths and
  content before each release.

## Before publication

1. Confirm the 2026 MIT attribution to bagstrata contributors. The package
   author matches the notice. Repository metadata cannot prove ownership.
2. Confirm a monitored private reporting channel for the code of conduct.
3. Confirm the upstream repository and package destination. Replace OWNER in
   the contribution example once known. YOUR_LOGIN and example issue numbers
   are substitutions for contributors.
4. Obtain explicit publication approval. No remote CI run or package registry
   ownership check is included in this local validation. Check the hosted
   README links and dashboard image when the repository URL is available.
