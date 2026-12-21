from __future__ import annotations

import json
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

import pytest

from bagstrata import Sample, read
from bagstrata.demo import demo
from bagstrata.readers.cdr import IMU, decode


@pytest.mark.parametrize("endian", ["<", ">"])
def test_cdr_alignment_and_endianness(endian: str) -> None:
    prefix = bytes((0, int(endian == "<"), 0, 0))
    body = struct.pack(endian + "iII", -1, 100, 2) + b"a\0\0\0"
    raw = prefix + body + struct.pack(endian + "37d", *range(37))
    row = decode("/imu", IMU, "cdr", 10, len(raw), raw)
    assert row.stamp_ns == -999999900 and row.frame == "a"
    assert row.values == {
        "qx": 0,
        "qy": 1,
        "qz": 2,
        "qw": 3,
        "wx": 13,
        "wy": 14,
        "wz": 15,
        "ax": 25,
        "ay": 26,
        "az": 27,
        "orientation_cov0": 4,
    }


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x01\x01\x00\x00",
        bytes(9),
        struct.pack(">IiII", 0, 2, 10**9, 1) + bytes(1),
        struct.pack(">IiII", 0, 2, 0, 1) + b"x",
    ],
)
def test_corrupt_cdr_keeps_record(data: bytes) -> None:
    row = decode("topic", IMU, "cdr", 27, len(data), data)
    assert row.error and row.stamp_ns is None and row.time_ns == 27
    assert not decode("topic", "unknown", "cdr", 27, len(data), data).error


def test_nonfinite_measurements() -> None:
    raw = (
        struct.pack("<IiII", 256, 0, 0, 4)
        + b"abc\0"
        + struct.pack("<37d", float("nan"), *range(36))
    )
    row = decode("/imu", IMU, "cdr", 7, len(raw), raw)
    assert row.error and "qx" not in row.values and row.values["qy"] == 0


def test_full_demo_and_read_only(tmp_path: Path) -> None:
    path = tmp_path / "my #bag?.db3"
    demo(path)
    original = path.read_bytes()
    rows = list(read(path))
    assert len(rows) == 2427 and all(not s.error for s in rows)
    assert rows[0].values["az"] == 9.81
    assert rows[1].values["vx"] == 1 and rows[1].frame == "odom"
    assert rows[2].values == {"lat": 23, "lon": 72, "alt": 40, "status": 0}
    assert path.read_bytes() == original
    with pytest.raises(FileExistsError):
        demo(path)


def test_broken_db(tmp_path: Path) -> None:
    path = tmp_path / "broken.db3"
    with pytest.raises(ValueError, match="cannot read"):
        list(read(path))
    assert not path.exists()
    demo(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM topics WHERE id=1")
    with pytest.raises(ValueError, match="orphan"):
        list(read(path))


def test_natural_split_order_and_mixed_directory(tmp_path: Path) -> None:
    for index in [10, 2, 1]:
        (tmp_path / f"part_{index}.jsonl").write_text(
            json.dumps({"topic": "a", "time_ns": index})
        )
    assert [s.time_ns for s in read(tmp_path)] == [1, 2, 10]
    (tmp_path / "part.db3").touch()
    with pytest.raises(ValueError, match="exactly one"):
        list(read(tmp_path))


@pytest.mark.parametrize(
    "line",
    [
        "",
        "null",
        "{}",
        '{"topic":"a","time_ns":1,"time_ns":2}',
        '{"topic":"a","time_ns":true}',
        '{"topic":"","time_ns":3}',
        '{"topic":"a","time_ns":1.5}',
        '{"topic":"a","time_ns":1,"values":{"a":NaN}}',
        '{"topic":"a","time_ns":1,"size":-3}',
        '{"topic":"a","time_ns":1,"values":[]}',
        '{"topic":"a","time_ns":1,"frame":0}',
    ],
)
def test_jsonl_errors_have_line_numbers(tmp_path: Path, line: str) -> None:
    path = tmp_path / "test.jsonl"
    path.write_text('{"topic":"ok","time_ns":1}\n' + line + "\n")
    rows = read(path)
    assert next(rows) == Sample("ok", 1)
    with pytest.raises(ValueError, match=r"test\.jsonl:2:"):
        next(rows)


def test_unknown_altitude_is_valid_gps() -> None:
    raw = struct.pack("<IiII", 256, 0, 0, 4) + b"gps\0" + bytes(8)
    raw += struct.pack("<3d", 10, 20, float("nan"))
    row = decode("/fix", "sensor_msgs/msg/NavSatFix", "cdr", 7, len(raw), raw)
    assert not row.error
    assert row.values == {"status": 0, "lat": 10, "lon": 20}


def test_equal_numeric_part_names_use_filename_tiebreak(tmp_path: Path) -> None:
    for part in ("1", "01"):
        row = {"topic": part, "time_ns": 0}
        (tmp_path / f"run_{part}.jsonl").write_text(json.dumps(row))
    assert [s.topic for s in read(tmp_path)] == ["01", "1"]


@pytest.mark.parametrize("storage", ["", " WITHOUT ROWID"])
@pytest.mark.parametrize("endian", ["<", ">"])
def test_sqlite_large_cdr_and_binary_metadata(
    tmp_path: Path, storage: str, endian: str
) -> None:
    p = tmp_path / "large.db3"
    header = (
        bytes([0, int(endian == "<"), 0, 0]) + struct.pack(endian + "iII", 12, 12, 2) + b"l\0"
    )
    point_cloud = header.ljust(2 * 1024**2, b"\0")
    with closing(sqlite3.connect(p)) as db, db:
        db.executescript(f"""
            CREATE TABLE topics(id INTEGER PRIMARY KEY, name, type, serialization_format);
            CREATE TABLE messages(id INTEGER PRIMARY KEY, topic_id, timestamp, data){storage};
            INSERT INTO topics VALUES (1, 'lidar', 'sensor_msgs/msg/PointCloud2', 'cdr');
            INSERT INTO topics VALUES (2, 'other', 'custom', 'cdr');
            INSERT INTO topics VALUES (3, 'raw', 'sensor_msgs/msg/Image', 'opaque');
        """)
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            [
                (8, 1, 1, b""),
                (5, 2, 5, point_cloud),
                (2, 1, 9, point_cloud),
                (6, 3, 3, point_cloud),
            ],
        )
    large, unknown, raw, empty = read(p)
    assert (large.frame, large.stamp_ns, large.size) == ("l", 12_000_000_012, len(point_cloud))
    assert [large.time_ns, unknown.time_ns, raw.time_ns, empty.time_ns] == [9, 5, 3, 1]
    assert not unknown.error and not raw.error
    assert unknown.stamp_ns is raw.stamp_ns is None
    assert unknown.size == raw.size == large.size
    assert empty.size == 0 and empty.error
