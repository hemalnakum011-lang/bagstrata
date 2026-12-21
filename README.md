# bagstrata

[![CI](https://github.com/hemalnakum011-lang/bagstrata/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hemalnakum011-lang/bagstrata/actions/workflows/ci.yml)
[![Python 3.9–3.13](https://img.shields.io/badge/python-3.9–3.13-146c78)](https://github.com/hemalnakum011-lang/bagstrata/blob/main/pyproject.toml)
[![License MIT](https://img.shields.io/badge/license-MIT-146c78)](https://github.com/hemalnakum011-lang/bagstrata/blob/main/LICENSE)

**Offline robotics telemetry analysis · 0.2.0 development branch**

Use bagstrata to find
gaps across sensor streams, measure recorder-to-header offsets and check
synchronization budgets before a regression reaches the next test run.

Read ROS 2 SQLite and MCAP, CSV, JSONL, MAVLink tlogs and DataFlash BIN. Inspect the timeline in a
self-contained HTML dashboard, compare two runs in JSON, or enforce a timing
profile in CI. The core uses only the Python standard library and works offline
without ROS or a running robot.

[Quick start](#try-a-reproducible-recording) · [Dashboard](#dashboard-walkthrough) ·
[CLI](#analyze-your-recording) · [Formats](#formats-and-limits) ·
[Architecture](#architecture) · [Contributing](#contributing)

[Engine and migration guide](docs/engine.md) · [Five worked examples](docs/examples.md) ·
[Reader validation](docs/formats.md) · [Benchmarks](docs/performance.md) ·
[Dashboard controls](docs/dashboard.md)

For large recordings, `--memory-mb 16` enables a temporary disk index with a
16 MiB SQLite cache. In a five-million-message synthetic run, peak RSS fell
from 2,043 to 32 MiB and runtime rose from 19 to 45 seconds. Actual cost
depends on message fields, findings, topic count and synchronization pairs.

## Try a reproducible recording

From the root of a checkout containing 0.2.0, use Python 3.9 or later. The demo creates a new file and prints
a matching JSON profile. Use an empty working directory for the generated files.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
mkdir -p build/demo
cd build/demo
bagstrata demo flight.db3 > profile.json
bagstrata analyze flight.db3 --profile profile.json --html report.html --fail-on never
bagstrata demo clean.db3 --clean > clean-profile.json
bagstrata compare clean.db3 flight.db3 --profile profile.json
```

## Dashboard walkthrough

![Synthetic run with overlapping IMU and odometry gaps near five seconds](docs/dashboard.png)

Open `report.html` locally in a browser with JavaScript enabled. The synthetic run
contains 2,427 messages, five errors and three warnings.

1. Click **5.050** in the **shared_gap** row to zoom.
   The 610 ms IMU gap and 700 ms odometry gap overlap for 550 ms.
2. Return to **Full recording**, filter to `/odom` and select the **age** event
   at 11.200 s. Ten records arrive with a 171 ms offset.
3. Check the baseline with the same profile. Expect zero findings and exit code 0.

```bash
bagstrata analyze clean.db3 --profile profile.json --fail-on warning
```

## Analyze your recording

```bash
bagstrata checks
bagstrata analyze run_0.db3 --check gaps --check clocks
bagstrata analyze path/to/split-bag --profile profile.json --json > report.json
bagstrata analyze other.mcap --html other.html --fail-on warning
bagstrata export run_0.db3 > samples.jsonl
bagstrata analyze samples.jsonl
```

`analyze` runs all installed detectors by default. Repeat `--check` to pin a subset.
The terminal shows the first 50 findings. JSON includes all findings. The HTML preview includes up to 20,000 and can contain sensitive telemetry.
New HTML and demo files are created exclusively. Shell redirection can overwrite
files, so keep input and output paths distinct.

| Exit | Meaning |
|---|---|
| 0 | No finding reaches the requested severity, or a non-analysis command succeeded |
| 1 | Analysis completed and met the failure threshold |
| 2 | Invalid arguments, input, configuration or output path |

By default only errors fail CI. Use `--fail-on warning` for any finding or
`--fail-on never` to gather evidence regardless of findings. Input errors still fail.
Comparison prints JSON changes in rates, gaps, offsets and finding counts, second
recording minus first. Compare similar durations and workloads. A missing metric
has a null delta. Add `--thresholds limits.json` for a regression gate. See the [CI example](docs/examples.md#4-gate-telemetry-changes-in-ci).

## Timing contract

```json
{
  "topics": {
    "/imu": {"hz": 100, "max_gap_ms": 30, "max_age_ms": 50},
    "/odom": {"hz": 20, "max_gap_ms": 150}
  },
  "sync": [{"source": "/odom", "target": "/imu", "max_skew_ms": 8}]
}
```

Every listed topic must have a message. An empty object for a topic checks
presence. Omit a budget to leave it unset. Numeric limits must be in the inclusive range `1e-9` to `1e12`. Keys and
topic names are case sensitive. Use a common time base for age and sync.

| Detector | Evidence and limits |
|---|---|
| `gaps` | A positive recorder interval strictly above max_gap_ms is an error. Without a budget, gaps over three nominal periods are warnings. The nominal period comes from hz or the median of at least four positive intervals. |
| `clocks` | Adjacent records in file order reveal recorder reversals and repeated or decreasing sensor stamps. A missing stamp breaks the comparison. |
| `age` | Consecutive absolute differences between recorder and sensor time above max_age_ms form an error. The worst offset keeps its sign. A missing stamp fails a configured age check. |

The engine also reports missing topics, decoding problems, and intervals where
two or more flagged gaps overlap. Touching endpoints have zero overlap.
Each sync source stamp is matched to the nearest target header stamp, with reuse.
A missing header, missing stream or excess skew fails a configured pair. The sync
finding spans the earliest to latest violating recorder times and reports their count. It may include
good samples between violations. The p95 uses nearest rank. Rate is (count − 1)
divided by the full recorder span. Negative recorder steps are excluded from gap statistics.

Gaps measure silence between recorded messages. They cannot prove packet loss,
identify a root cause, or detect silence after the last message. Offsets can
include clock differences. Reordered messages and simulated clock resets require
review. This is an offline diagnostic tool. Do not use a passing report to
authorize flight.

## Python API

```python
from pathlib import Path
from bagstrata import Limit, Profile, analyze, read
from bagstrata.render import html

profile = Profile({"/imu": Limit(hz=100, max_gap_ms=30)})
report = analyze(read("flight.db3"), profile)
for event in report.findings:
    print(event.code, event.topics, event.start_ns, event.detail)
Path("analysis.html").write_text(html(report, read("flight.db3")), encoding="utf-8")
print("CI failure", report.failed())
```

`read` streams normalized samples. `analyze` retains metadata and selected
measurements per sample in memory, then sorts intervals and sync targets.
Memory grows with messages and findings. Keep runs bounded on small devices.
A standalone program can pass its own iterable of `Sample` objects or use
`registry={**discover(), "local": Detector("summary", run)}` with `analyze`.

## Formats and limits

- **SQLite** opens rosbag2 .db3 files read-only in message ID order. Python receives
  up to 4 KiB per supported CDR payload. Python 3.11+ with SQLite 3.37+
  can read these prefixes incrementally on standard rowid tables. Older
  runtimes and tables without rowids may load the whole BLOB in SQLite.
  Use a finalized recording.
- **MCAP** reads uncompressed records and optional Zstandard or LZ4 chunks in file order
  with a 128 MiB limit per record. Install `.[compression]` for compressed data.
  Chunk and data-section CRCs are checked when present. Summary indexes
  and summary CRCs are outside scope. Recorder time uses log_time.
- **CSV** requires integer time_ns. Add topic, stamp_ns and numeric fields.
- **MAVLink** timestamped .tlog uses `.[flight]`. **DataFlash** .BIN accepts
  FMT-defined records with supported leading TimeUS or TimeMS fields.
  See [formats](docs/formats.md) for dialects and limitations.
- **Directories** must represent one recording with one storage format. Parts
  are ordered naturally by filename, so part 2 precedes part 10. Equal numeric parts use the full filename as a tie-breaker. Metadata YAML
  is ignored. Keep exports and unrelated runs outside a bag directory.
- **CDR1** supports both byte orders for known header-first message types in
  [the decoder](src/bagstrata/readers/cdr.py). IMU, Odometry and NavSatFix
  also expose selected numeric fields. Oversized prefixes and invalid data
  produce warnings. Unknown types retain recorder timing only.
- **JSON Lines** accepts one UTF-8 object per line. Required fields are
  `topic` and integer `time_ns`. Optional fields are `stamp_ns` (integer or null),
  `size` in bytes, `kind`, `frame`, `values` (finite numeric map) and `error`.
  Use an integer-preserving JSON reader for epoch nanoseconds. Exports may
  include locations, topic names and frame IDs. Review them before sharing.

```json
{"topic":"/imu","time_ns":13000000,"stamp_ns":10000000,"values":{"az":9.81}}
```

## Architecture

```mermaid
flowchart TD
    A["SQLite · MCAP"] --> B["Storage readers + CDR decoding"]
    B --> C["Sample stream"]
    J["JSON Lines · CSV · MAVLink · DataFlash"] --> C
    C --> X["export · JSON Lines"]
    C --> D["Topic traces in RAM or SQLite"]
    D --> E["Trace · statistics and detectors"]
    P["Timing profile"] --> E
    P --> F["Cross-topic analysis"]
    D --> F
    E -->|Gap intervals| F
    E --> G["Report"]
    F -->|Shared gaps and sync| G
    G --> H["Terminal · JSON · offline HTML"]
    G --> I["Multi-run comparisons and gates"]
    G --> K["Incident windows"]
    C --> L["Clock calibration and alignment"]
```


Readers yield `Sample` records. The engine groups them into per-topic `Trace`
objects and calls each detector once per trace. The registry discovers modules
in `src/bagstrata/checks/`. The engine combines findings with synchronization
and overlap results. Renderers consume one versioned report.

## Contributing

From the repository root, activate the development environment created above.
Run the baseline checks before adding a detector.

```bash
source .venv/bin/activate
python -m pytest -q
ruff check .
ruff format --check .
bagstrata checks
```

Start with [the gap detector](src/bagstrata/checks/gaps.py) and
[its tests](tests/test_analysis.py). Use synthetic samples to reproduce an
unexpected result. Each detector needs just one module and one test file.
See [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md).

MIT license. Format references include the [MCAP specification](https://mcap.dev/spec)
and [rosbag2 SQLite storage](https://github.com/ros2/rosbag2/tree/rolling/rosbag2_storage_sqlite3).
