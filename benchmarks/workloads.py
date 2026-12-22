"""Linux benchmark. Run one workload per process and compare report fingerprints."""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import sqlite3
import struct
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from bagstrata import Limit, Pair, Profile, Report, Sample, analyze, read

START = 1_700_000_000_000_000_001
STEP = 1_000_000


def stream(workload: str, n: int) -> Iterator[Sample]:
    if workload == "imu":
        for i in range(n):
            t = START + i * STEP
            yield Sample("/imu", t, t - 4000, 312, "imu", "body", {"az": 9.81, "wx": i % 20})
    elif workload == "async":
        # One 1 kHz source, one 100 Hz and one 10 Hz channel with independent phases.
        count = 0
        for i in range(n):
            t = START + i * STEP
            for name, stride, delay in (
                ("imu", 1, 0),
                ("odom", 10, 35000),
                ("gps", 100, 78000),
            ):
                if i % stride == 0:
                    yield Sample(name, t + delay, t + delay - 1234)
                    count += 1
                    if count == n:
                        return
    elif workload == "dense":
        for i in range(n):
            t = START + i * STEP
            yield Sample("dense", t, t - (10 * STEP if i % 10 == 9 else 0))
    elif workload == "clocks":
        for i in range(n):
            # Missing headers, 30 s pauses and 2 s recorder resets.
            t = START + STEP * (i + 30000 * (i // 18000) - 2000 * (i // 25000))
            yield Sample("clock", t, t - 1 if i % 17 else None)
    elif workload == "many":
        names = [f"/sensor/{i}" for i in range(384)]
        for i in range(n):
            t = START + 10000 * i
            yield Sample(names[i % len(names)], t, t - i % 5)
    else:
        raise ValueError(workload)


def profile(workload: str) -> Profile:
    if workload == "async":
        return Profile(sync=(Pair("odom", "imu", 1), Pair("gps", "imu", 1)))
    if workload == "dense":
        return Profile({"dense": Limit(max_age_ms=1)})
    if workload == "clocks":
        return Profile({"clock": Limit(max_age_ms=1)})
    return Profile()


def lidar(path: Path, count: int) -> None:
    """Write actual 2 MiB rosbag2 SQLite BLOBs with valid PointCloud2 header prefixes."""
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE topics(id INTEGER PRIMARY KEY, name, type, serialization_format);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id, timestamp, data BLOB);
            INSERT INTO topics VALUES(1,'/lidar','sensor_msgs/msg/PointCloud2','cdr');
        """)
        for i in range(count):
            t = START + i * 100_000_000
            header = struct.pack("<IiII", 256, *divmod(t - 123, 10**9), 6) + b"lidar\0"
            payload = header.ljust(2 * 1024**2, b"\0")
            db.execute("INSERT INTO messages VALUES(?,1,?,?)", (i, t, payload))


def fingerprint(report: Report) -> str:
    digest = hashlib.sha256()
    digest.update(repr((report.start_ns, report.end_ns, report.topics, report.sync)).encode())
    for event in report.findings:
        digest.update(repr(event).encode())
    return digest.hexdigest()


def measure(workload: str, n: int, cache: int | None) -> None:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        index = folder / "index"
        index.mkdir()
        stop = Event()
        peak = 0
        source = folder / "lidar.db3"
        if workload == "lidar":
            lidar(source, n)
        inputs = read(source) if source.exists() else stream(workload, n)
        settings = profile(workload)

        def observe() -> None:
            nonlocal peak
            while not stop.wait(0.025):
                with suppress(FileNotFoundError):
                    peak = max(peak, sum(f.stat().st_size for f in index.glob("*/*")))

        watcher = Thread(target=observe)
        watcher.start()
        usage = resource.getrusage(resource.RUSAGE_SELF)
        started = time.perf_counter()
        try:
            result = analyze(inputs, settings, memory_mb=cache, temp_dir=str(index))
        finally:
            elapsed = time.perf_counter() - started
            end = resource.getrusage(resource.RUSAGE_SELF)
            stop.set()
            watcher.join()
        assert sum(topic["count"] for topic in result.topics.values()) == n
        assert not list(index.iterdir())
        cpu = end.ru_utime + end.ru_stime - usage.ru_utime - usage.ru_stime
        print(
            json.dumps(
                dict(
                    workload=workload,
                    n=n,
                    cache_mib=cache,
                    wall_s=round(elapsed, 4),
                    cpu_s=round(cpu, 4),
                    cpu_pct=round(cpu * 100 / elapsed, 1),
                    rows_s=round(n / elapsed),
                    rss_kib=end.ru_maxrss,
                    input_bytes=source.stat().st_size if source.exists() else 0,
                    temp_bytes=peak,
                    blocks_written=end.ru_oublock - usage.ru_oublock,
                    findings=Counter(f.code for f in result.findings),
                    fingerprint=fingerprint(result),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "workload", choices=["imu", "async", "dense", "clocks", "many", "lidar"]
    )
    parser.add_argument("count", type=int)
    parser.add_argument(
        "--cache", type=int, default=16, help="SQLite MiB, zero for memory mode"
    )
    args = parser.parse_args()
    measure(args.workload, args.count, args.cache or None)
