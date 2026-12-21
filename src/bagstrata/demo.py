"""A reproducible rosbag2 SQLite fixture containing complete little-endian CDR messages."""

from __future__ import annotations

import math
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

from .model import MS, SEC
from .readers.cdr import GPS, IMU, ODOM

TOPICS = (("/imu", IMU, 100), ("/odom", ODOM, 20), ("/fix", GPS, 5))
PROFILE = {
    "topics": {
        name: {"hz": hz, "max_gap_ms": 3000 / hz, "max_age_ms": 50} for name, _, hz in TOPICS
    },
    "sync": [{"source": "/odom", "target": "/imu", "max_skew_ms": 8}],
}


def _text(value: str) -> bytes:
    raw = value.encode() + bytes(1)
    return struct.pack("<I", len(raw)) + raw


def _data(kind: str, stamp: int, t: float) -> bytes:
    frame = {IMU: "imu_link", ODOM: "odom", GPS: "gps_link"}[kind]
    raw = struct.pack("<iI", *divmod(stamp, SEC)) + _text(frame)
    if kind == ODOM:
        raw += bytes(-len(raw) % 4) + _text("base_link")
        fields = [0.0] * 85
        fields[0], fields[6], fields[43] = t, 1.0, 1.0
    elif kind == IMU:
        fields = [0.0] * 37
        fields[3], fields[15], fields[27] = 1.0, math.sin(t) / 10, 9.81
    else:
        raw += bytes(1) + bytes(-(len(raw) + 1) % 2) + struct.pack("<H", 1)
        fields = [23.0, 72.0 + t / 100000, 40.0] + [0.0] * 9
    raw += bytes(-len(raw) % 8) + struct.pack(f"<{len(fields)}d", *fields)
    if kind == GPS:
        raw += bytes(1)
    return bytes((0, 1, 0, 0)) + raw


def demo(path: Path, *, clean: bool = False) -> None:
    """Create a new 20-second recording. Refuse to overwrite an existing path."""
    if path.suffix != ".db3":
        raise ValueError("demo needs a .db3 output path")
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE topics(id INTEGER PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL,
                serialization_format TEXT NOT NULL, offered_qos_profiles TEXT NOT NULL);
            CREATE TABLE messages(id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL,
                timestamp INTEGER NOT NULL, data BLOB NOT NULL);
            CREATE INDEX timestamp_idx ON messages(timestamp ASC);
        """)
        db.executemany(
            "INSERT INTO topics VALUES (?, ?, ?, 'cdr', '')",
            [(i, name, kind) for i, (name, kind, _) in enumerate(TOPICS, 1)],
        )
        for tick in range(2000):
            now = 1700000000 * SEC + tick * 10 * MS
            for i, (_, kind, hz) in enumerate(TOPICS, 1):
                if tick % (100 // hz):
                    continue
                age = 4
                if not clean:
                    if kind == IMU and 500 <= tick < 560:
                        continue
                    if kind == ODOM and 510 <= tick < 575:
                        continue
                    if kind == ODOM and 1120 <= tick < 1170:
                        age = 171
                    if kind == GPS and tick == 1540:
                        age = 804
                payload = _data(kind, now - age * MS, tick / 100)
                db.execute(
                    "INSERT INTO messages(topic_id,timestamp,data) VALUES (?,?,?)",
                    (i, now, payload),
                )
