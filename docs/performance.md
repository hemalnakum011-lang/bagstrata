# Large recordings

Use the default in-memory path for short recordings. Choose a temporary SQLite
index when retaining every Python sample would be too expensive.

```python
from bagstrata import analyze, read

report = analyze(read("flight.db3"), memory_mb=16, topics=["/imu"], progress=print)
print(report.topics)
```

- `memory_mb` sets the SQLite page-cache target in MiB. It is **not a process
  memory ceiling**. The index stores chunks from up to 1,024 input messages
  at once, per-topic weighted histograms and stamps for configured sync
  targets. Histogram keys use fixed-width biased integers so unsigned times,
  negative times and differences remain exact. Matching uses predecessor
  and successor index lookups. Detector input stays in recording order.
- Topic filters use exact names. Optional `start_ns` and `end_ns` are inclusive
  absolute recorder nanoseconds. Required topics and sync pairs still apply
  after filtering. Progress counts scanned input records every 10,000 rows
  and at end of ingestion. Detector passes follow ingestion.
- Set `temp_dir` to an existing writable directory with adequate space.
  The disposable index is removed on normal exit, exceptions and Python
  interrupts. Forced process termination may leave data behind.
- Memory also includes reader buffers, the current chunks, topic metadata,
  findings, overlapping gap edges and any plugin allocations. Prefer iteration
  to indexing or slicing in plugins. Repeated decoding, high-cardinality
  histograms and sync lookups cost time. Dense anomalies can still exhaust
  memory. Measure your own workload before sizing deployment infrastructure.

## Synthetic benchmark

Linux x86-64, Intel i5-13420H, CPython 3.10.12. One fresh process per point.
The generator produces a single regular stamped 1 kHz stream with no numeric
fields, no violations and no sync pairs. Timings include generation, analysis
with all default checks and temporary index cleanup. They exclude imports,
detector discovery, file parsing, report rendering and browser costs.
RSS is Linux ru_maxrss converted from KiB. Disk is the maximum observed
logical size of temporary files at ingestion progress callbacks and before
the clocks detector. No source recording was written. Single runs on a shared
machine characterize a workload and do not establish throughput guarantees.

| Rows | Mode | Seconds | Rows/s | Peak RSS MiB | Temp MiB |
|---:|---|---:|---:|---:|---:|
| 10,000 | original | 0.027 | 366,030 | 18.50 | 0.00 |
| 10,000 | disk | 0.090 | 111,087 | 16.86 | 0.59 |
| 100,000 | original | 0.345 | 289,965 | 55.62 | 0.00 |
| 100,000 | disk | 0.884 | 113,109 | 22.12 | 5.79 |
| 1,000,000 | original | 3.921 | 255,047 | 427.63 | 0.00 |
| 1,000,000 | disk | 9.030 | 110,738 | 32.38 | 57.78 |
| 5,000,000 | original | 19.354 | 258,345 | 2043.43 | 0.00 |
| 5,000,000 | disk | 44.910 | 111,333 | 32.38 | 288.85 |

At five million samples, the 16 MiB index used about 63 times less peak RSS
and took 2.32 times as long as the original analyzer. For reproduction from a
checkout with the original Git history, use an activated environment and run
from the project root. The largest baseline requires over 2 GiB of free memory.

```bash
mkdir -p build/original
git archive 61ad502 src | tar -x -C build/original
for n in 10000 100000 1000000 5000000; do
    PYTHONPATH=build/original/src python benchmarks/scale.py "$n" original
    PYTHONPATH=src python benchmarks/scale.py "$n" disk
done
```

Output columns are mode, samples, seconds, samples per second, peak RSS in
KiB and logical temporary bytes.
