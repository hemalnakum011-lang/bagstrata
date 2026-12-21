import struct
import zlib
from pathlib import Path

import pytest

from bagstrata import read
from bagstrata.readers.mcap import MAGIC, MAX_RECORD


def text(s: str) -> bytes:
    raw = s.encode()
    return struct.pack("<I", len(raw)) + raw


def record(tag: int, payload: bytes) -> bytes:
    return struct.pack("<BQ", tag, len(payload)) + payload


def bag(body: bytes) -> bytes:
    return (
        MAGIC
        + record(1, text("ros2") + text("tests"))
        + body
        + record(15, bytes(4))
        + record(2, bytes(20))
        + MAGIC
    )


def chunk(payload: bytes, compression: str = "", crc: int = 0) -> bytes:
    return record(
        6,
        struct.pack("<QQQI", 20, 20, len(payload), crc)
        + text(compression)
        + struct.pack("<Q", len(payload))
        + payload,
    )


SCHEMA = record(
    3, struct.pack("<H", 1) + text("std_msgs/msg/Header") + text("ros2msg") + bytes(4)
)
CHANNEL = record(4, struct.pack("<HH", 5, 1) + text("/clocked") + text("cdr") + bytes(4))
HEADER = struct.pack("<IiII", 256, 0, 7, 2) + b"f\0"
MESSAGE = record(5, struct.pack("<HIQQ", 5, 2, 20, 19) + HEADER)


@pytest.mark.parametrize(
    "records",
    [
        SCHEMA + CHANNEL + MESSAGE,
        chunk(SCHEMA + CHANNEL) + chunk(MESSAGE, crc=zlib.crc32(MESSAGE)),
        SCHEMA + CHANNEL + chunk(MESSAGE),
    ],
)
def test_uncompressed_mcap(tmp_path: Path, records: bytes) -> None:
    path = tmp_path / "a.mcap"
    path.write_bytes(bag(records))
    (row,) = read(path)
    assert (row.topic, row.frame, row.time_ns, row.stamp_ns, row.size) == (
        "/clocked",
        "f",
        20,
        7,
        len(HEADER),
    )


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"bad", "magic"),
        (bag(MESSAGE)[:-1], "trailing"),
        (bag(MESSAGE), "channel"),
        (bag(CHANNEL), "schema"),
        (bag(chunk(MESSAGE, crc=1)), "CRC"),
        (bag(chunk(MESSAGE, "zstd")), "compression"),
        (bag(chunk(chunk(MESSAGE))), "nested"),
        (bag(record(5, b"a")), "truncated"),
        (bag(struct.pack("<BQ", 3, MAX_RECORD + 1)), "128 MiB"),
    ],
)
def test_invalid_mcap(tmp_path: Path, raw: bytes, reason: str) -> None:
    path = tmp_path / "bad.mcap"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match=reason):
        list(read(path))


@pytest.mark.parametrize(
    "extra",
    [
        CHANNEL.replace(b"/clocked", b"/changed"),
        SCHEMA.replace(b"Header", b"OtherX"),
        SCHEMA.replace(b"\x01\x00", b"\x00\x00", 1),
    ],
)
def test_conflicting_ids(tmp_path: Path, extra: bytes) -> None:
    path = tmp_path / "conflict.mcap"
    path.write_bytes(bag(SCHEMA + CHANNEL + extra + MESSAGE))
    with pytest.raises(ValueError, match="conflicting"):
        list(read(path))


def test_repeated_definitions(tmp_path: Path) -> None:
    path = tmp_path / "repeat.mcap"
    path.write_bytes(bag(chunk(SCHEMA + CHANNEL + MESSAGE) * 2))
    assert len(list(read(path))) == 2


def test_data_crc(tmp_path: Path) -> None:
    file = tmp_path / "checked.mcap"
    raw = bag(SCHEMA + CHANNEL + MESSAGE)
    prefix = raw[:-50]
    file.write_bytes(prefix + record(15, struct.pack("<I", zlib.crc32(prefix))) + raw[-37:])
    assert len(list(read(file))) == 1
    file.write_bytes(file.read_bytes().replace(b"/clocked", b"/changed"))
    with pytest.raises(ValueError, match="data section CRC"):
        list(read(file))


@pytest.mark.parametrize(
    "raw",
    [
        bag(record(1, text("a") + text("b"))),
        bag(record(2, bytes(20))),
        bag(
            record(3, struct.pack("<H", 1) + text("t") + text("ros2msg") + struct.pack("<I", 1))
        ),
        bag(SCHEMA + record(4, CHANNEL[9:-4] + struct.pack("<I", 1) + b"x")),
        bag(b"")[:-37] + MAGIC,
        MAGIC + bag(b"")[34:],
    ],
)
def test_structure(tmp_path: Path, raw: bytes) -> None:
    path = tmp_path / "broken.mcap"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        list(read(path))


@pytest.mark.parametrize(
    "extra",
    [
        SCHEMA.replace(b"ros2msg", b"ros2idl"),
        record(3, SCHEMA[9:-4] + struct.pack("<I", 1) + b"x"),
        record(3, struct.pack("<H", 2) + SCHEMA[11:])
        + record(4, struct.pack("<HH", 5, 2) + CHANNEL[13:]),
        record(4, CHANNEL[9:-4] + struct.pack("<I", 10) + text("x") + text("y")),
    ],
)
def test_definition_identity(tmp_path: Path, extra: bytes) -> None:
    p = tmp_path / "conflict.mcap"
    p.write_bytes(bag(SCHEMA + CHANNEL + extra + MESSAGE))
    with pytest.raises(ValueError, match="conflicting"):
        list(read(p))


@pytest.mark.parametrize("summary,offsets", [(1, 0), (500, 0), (80, 60)])
def test_footer_offsets(tmp_path: Path, summary: int, offsets: int) -> None:
    p = tmp_path / "bad.mcap"
    raw = bag(SCHEMA + CHANNEL + MESSAGE)
    p.write_bytes(raw[:-37] + record(2, struct.pack("<QQI", summary, offsets, 0)) + MAGIC)
    with pytest.raises(ValueError, match=r"footer|bounds"):
        list(read(p))
