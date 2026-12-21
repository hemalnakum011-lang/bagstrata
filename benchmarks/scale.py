"""One isolated Linux process per benchmark point."""

import json
import resource
import sys
import tempfile
import time
from pathlib import Path

from bagstrata import Detector, Sample, Trace, analyze, discover

n = int(sys.argv[1])
mode = sys.argv[2]
with tempfile.TemporaryDirectory() as tmp:
    peak = [0]

    def progress(count: int) -> None:
        peak[0] = max(
            peak[0], sum(p.stat().st_size for p in Path(tmp).rglob("*") if p.is_file())
        )

    options = {} if mode == "original" else dict(memory_mb=16, temp_dir=tmp, progress=progress)
    detectors = discover()
    clocks = detectors["clocks"]

    def measured(trace: Trace):
        progress(len(trace.samples))
        return clocks.run(trace)

    detectors["clocks"] = Detector(clocks.summary, measured)
    start = time.perf_counter()
    rows = (
        Sample(
            "/imu", 1700000000000000000 + i * 1000000, 1699999999999999999 + i * 1000000, 128
        )
        for i in range(n)
    )
    report = analyze(rows, registry=detectors, **options)
    elapsed = time.perf_counter() - start
    assert not report.findings and report.topics["/imu"]["count"] == n
    print(
        json.dumps(
            [
                mode,
                n,
                elapsed,
                n / elapsed,
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                peak[0],
            ]
        ),
        flush=True,
    )
