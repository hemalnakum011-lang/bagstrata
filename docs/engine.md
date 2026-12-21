# Telemetry engine guide

## Installation and migration

Use a checkout containing 0.2.0. The public main branch can be older.
From the project root on Linux or macOS, run the following in a fresh shell.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install .
bagstrata --version
```

The wheel has no required runtime dependencies. Install
`python -m pip install '.[compression,flight]'` for both compressed codecs and
MAVLink. For development use `python -m pip install -e '.[dev,validation,compression,flight,release]'`.
See [reader contracts and evidence](formats.md) for accepted subsets.

The 0.1 Python entry points and report schema 1 remain available. With no
budget, analysis still uses memory. Two-file compare still emits its original
delta object unless a history option is given. Stored HTML files are
self-contained and do not update automatically. New HTML previews include
sampled values and have display limits. Use JSON for complete findings.
The directory reader now recognizes more extensions, so move unrelated CSV,
BIN and tlog files outside recording directories. MCAP framing and supplied
data CRC checks are stricter. Re-export incomplete files with the source tool.

## Data flow

```mermaid
flowchart LR
    A[Reader] --> B[Sample stream]
    B --> C[Recorder filters]
    C --> D[RAM or temporary SQLite]
    D --> E[Trace and detector registry]
    E --> F[Statistics and cross-topic checks]
    F --> G[Report v1]
    G --> H[Incident grouping]
    G --> I[History and regression gates]
    G --> J[Offline report]
    C --> K[Second-pass plot extrema]
    K --> J
    C --> L[Clock calibration and matching]
    C --> M[JSONL export]
```

The analysis pass groups by topic in file order. Profile pairs and detectors
run after ingestion. The SQLite index lives only inside the call. Consume
detector traces immediately. Callers own input iterators. Readers and temporary
files are closed on normal completion and Python exceptions. See
[performance](performance.md) for cache sizing, limits and measured costs.

## CLI reference

Run `bagstrata COMMAND --help` for parameter types. All times ending in
`_ns` or `-ns` are integer nanoseconds. JSON consumers must preserve integers
beyond 53 bits. Negative times are valid for absolute recording bounds.

| Command | Result and options |
|---|---|
| `checks` | Installed detector names and summaries |
| `demo PATH [--clean]` | New synthetic DB3 and profile on stdout |
| `export PATH` | One normalized Sample per JSONL line |
| `extract PATH --start S --end S` | Inclusive seconds from the minimum recorder timestamp across the whole input, up to nine decimal places |
| `analyze PATH` | Text, `--json`, optional new `--html FILE`, `--fail-on warning\|error\|never` |
| `incidents PATH [--gap S]` | Incident list and original finding array |
| `investigate PATH --incident ID` | One sequence, optional `--gap S --pre S --post S --export FILE` |
| `align PATH --source A --target B --tolerance-ns N` | Directed matches with optional calibration, described below |
| `compare BASE FILE [FILE ...]` | Legacy delta or history with `--history`, `--thresholds FILE` or `--html FILE` |

All reading commands accept `--progress` on stderr. Use `--topic NAME`
repeatedly except on align. Absolute inclusive `--start-ns` and `--end-ns`
apply to all reading commands except extract. Analyze, incidents, investigate
and compare also accept `--profile FILE`, repeatable `--check NAME`,
`--memory-mb N` and `--temp-dir DIR`. For these commands filtering happens
before checking required topics. Relative extraction computes its origin
before topic filtering. HTML plots, history, extracts and incident exports
reread files. Keep inputs finalized and unchanged. Write exports outside input
directories. Discard partial redirected output after errors. Exit 0 means the
command succeeded, 1 means a configured gate failed, 2 indicates an input or
usage error and 130 indicates an interrupted operation.

## Python API and time alignment

After the README demo, run from the directory containing flight.db3.

```python
from bagstrata import analyze, read
from bagstrata.alignment import align, fit_clock
from bagstrata.incidents import extract, incidents
from bagstrata.regression import history
from bagstrata.render import html

rows = list(read("flight.db3"))
report = analyze(rows, memory_mb=16)
windows = incidents(report, gap_ns=1_000_000)
first = windows[0]
context = list(extract(rows, first["start_ns"], first["end_ns"]))
preview = html(report, rows)
result = align(
    (s for s in rows if s.topic == "/odom"),
    (s for s in rows if s.topic == "/imu"),
    tolerance_ns=8_000_000,
)
clock = fit_clock([(0, 7), (1_000_000, 1_000_008), (2_000_000, 2_000_009)])
print(result.coverage, clock.drift_ppm)
summary = history(
    analyze(read("clean.db3")), [("flight", report)], thresholds={"max_gap_ms": 20}
)
assert not summary["passed"]
```

Choose `source_domain` and `target_domain` independently as `stamp` (default)
or `record`. CLI equivalents are `--source-domain` and `--target-domain`.
Same-domain matching assumes a common clock unless a calibration is supplied.
Different domains require a Clock, supplied as `clock=` or estimated from
`--anchors FILE`. Anchors are a JSON array of at least three strictly
increasing [target_ns, source_ns] pairs describing the **same physical events**.
Never pair unrelated samples just because their array positions agree.

For target x and source y subtract the first pair to obtain u and v. The
least-squares slope is (n Σuv − Σu Σv) / (n Σu² − (Σu)²). Offset at the
anchor is y₀ − x₀ + round(mean(v) − slope × mean(u)). Conversion adds the
rounded slope × u to the translated anchor. Rational arithmetic preserves
epoch precision. Drift in ppm is one million times (slope − 1). RMS and
maximum calibration residuals measure fit to the supplied pairs. Outliers,
short spans, resets and time-varying latency can invalidate extrapolation.
Calibration is an explicit transformation and emits no detector findings.

`--method nearest` chooses the closer target with earlier ties. Previous
and next are inclusive. Linear requires repeatable `--field` names
(Python `fields`) for continuous quantities with consistent units and frames.
It requires exact or bracketing observations with all requested fields.
For endpoints a and b the right weight is (s − a)/(b − a). Do not interpolate
categories, angles across wrap, or quaternion components this way.
Tolerance is inclusive and applies to both endpoints. Missing stamps and
unmatched rows keep their source position. Target reuse is allowed.
Select one stream per side and ensure timestamps are unambiguous before use.
Target sorting and returned matches are in memory. Filter long runs first.

Alignment schema 1 contains `clock` or null, `matches`, `missing_targets`,
`coverage`, `rms_ns`, `max_ns` and `confidence`. Each match has `source_ns`,
converted `target_ns` array, `distance_ns` and `values`. No match gives an
empty array and null distance. Distance is the largest endpoint separation.
RMS and maximum use matched rows. Coverage is matched/source count.
Confidence describes evidence only. Fewer than three distinct matched times
on either side means insufficient. Otherwise missing observations imply
partial coverage, and complete means full coverage. Excess calibration
residuals or matched targets outside the calibration span yield uncertain.
Even complete coverage cannot establish physical synchronization.

## Incident schema 1

Sort findings by start, end and original index. Join the next interval when
its start is within the nonnegative gap allowance of the current maximum end.
This transitive rule can join distant events through one long finding.
The list contains `schema`, `incidents` and `findings`. Each incident contains
a one-based `id`, inclusive `start_ns` and `end_ns`, elapsed `duration_ns`,
sorted `topics`, zero-based `indices`, `earliest_index` and `relationships`.
Each join names the prior event reaching furthest and the next event via
`from_index` and `to_index`. Evidence includes `common_topics`, `separation_ns`,
`overlap_ns` and relation overlap, touch or near. Point events can have zero
duration. These links show temporal association only. Missing streams may be
represented at the recording start, so earliest evidence need not be onset.

Investigation returns `schema`, `incident`, padded `window_ns` and chronological
`sequence` with original indices. Reuse identical profile, filters and gap for
stable IDs. Export includes all selected telemetry in that window in file order.
Each row follows the [JSONL contract](../README.md#formats-and-limits).

## Comparison schema 1

History uses the first file as baseline. Each entry in `runs` has a name,
duration_ns, messages, findings, added and removed topic lists, finding_delta,
per-topic metrics, failures and passed. Top-level baseline, thresholds and
passed describe the entire ordered history. Save JSON to retain the history.
Absolute delta is candidate minus baseline. Percent is 100 × delta / baseline,
null for zero or unavailable baselines. Thresholds are nonnegative JSON
numbers keyed by rate_hz, max_gap_ms, p95_gap_ms or p95_abs_age_ms. Append
`_pct` for relative limits. Lower rate or higher gaps and age are adverse.
Equality passes. Required missing metrics and removed topics fail any
configured gate. New topics are listed for review. With no gates, passed
means no threshold was requested. A profile alone does not gate comparison.

`gap_tv` is half the sum of absolute differences in normalized interval-bin
frequencies. Zero gaps have a separate bin and positive gaps use powers
of two in ns. Ignore negative steps. Values range from 0 to 1. Missing
interval evidence fails this gate. Compare runs with similar workloads.
Python callers supply `histograms={name: distribution(rows), ...}` for
the baseline and every candidate. CLI history computes them automatically.

![Three synthetic trials with one regression](comparison.png)

See [examples](examples.md), [dashboard controls](dashboard.md) and the
[plugin development contract](../CONTRIBUTING.md).

## Troubleshooting

- Unknown format or mixed directory — point at one file or collect only
  consecutive parts of one recording. Move outputs elsewhere.
- Missing headers — inspect an export, check message type and encoding, or
  explicitly choose record time for both alignment domains.
- SQLite disk error — choose a writable local temp directory and budget for
  metadata, distinct histogram keys and configured synchronization indexes.
- Missing plots — provide rows to html, select a visible topic, check decoded
  fields and inspect the preview limits. No interpolation is performed by
  the analysis plot sampler.
