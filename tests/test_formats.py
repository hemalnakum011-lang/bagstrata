"""Cross-format evidence from independent writers and malformed-record tests."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

from bagstrata import Sample, analyze, read
from bagstrata.readers.mcap import MAX_RECORD, _expand


def test_csv_jsonl_equivalence(tmp_path: Path) -> None:
    csv = tmp_path / "a.CSV"
    data = tmp_path / "a.jsonl"
    start = 2**63 + 222
    rows = [
        {"topic": "a,b", "time_ns": start + i, "stamp_ns": start + i - 2, "values": {"x": i}}
        for i in range(8)
    ]
    data.write_text("".join(json.dumps(r) + "\n" for r in rows))
    csv.write_text(
        "topic,time_ns,stamp_ns,x\n"
        + "".join(f'"a,b",{start + i},{start + i - 2},{i}\n' for i in range(8)),
        encoding="utf-8-sig",
    )
    assert list(read(data)) == list(read(csv))
    assert analyze(read(data)) == analyze(read(csv))


def test_csv_missing_fields(tmp_path: Path) -> None:
    p = tmp_path / "speed.csv"
    p.write_text("time_ns,stamp_ns,x,y\n0,,,2.5\n")
    assert list(read(p)) == [Sample("speed", 0, values={"y": 2.5})]


@pytest.mark.parametrize(
    "data",
    [
        "",
        "time\n1",
        "time_ns,time_ns\n1,2",
        "time_ns,\n1,2",
        "time_ns,x\n1",
        "time_ns\n1,2",
        "time_ns\n1.2",
        "time_ns\n18446744073709551616",
        "time_ns,stamp_ns\n0,nan",
        "time_ns,topic\n0,",
        "time_ns,x\n0,nan",
        "time_ns,x\n0,inf",
        'time_ns,x\n0,"1',
    ],
)
def test_bad_csv(tmp_path: Path, data: str) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(data)
    with pytest.raises(ValueError, match=r"bad.csv:\d+:"):
        list(read(path))


@pytest.mark.parametrize("compression", ["LZ4", "ZSTD", "NONE"])
def test_reference_writer(tmp_path: Path, compression: str) -> None:
    writer = pytest.importorskip("mcap.writer")
    path = tmp_path / "stream.mcap"
    times = [2**63 + 11, 2**63 + 10, 2**63 + 12]
    with path.open("wb") as f:
        w = writer.Writer(
            f, chunk_size=20, compression=getattr(writer.CompressionType, compression)
        )
        w.start()
        channel = w.register_channel("/a", "raw", 0)
        for t in times:
            w.add_message(channel, t, b"abc", t)
        w.finish()
    assert list(read(path)) == [Sample("/a", t, size=3) for t in times]


@pytest.mark.parametrize("codec", ["zstd", "lz4"])
def test_codec_validation(codec: str) -> None:
    module = pytest.importorskip("lz4.frame" if codec == "lz4" else "zstandard")
    compressed = module.compress(b"test")
    assert _expand(codec, compressed, 4) == b"test"
    for bad in (compressed[:-1], compressed + b"x", b"nonsense"):
        with pytest.raises(ValueError):
            _expand(codec, bad, 4)
    with pytest.raises(ValueError, match="128 MiB"):
        _expand(codec, compressed, MAX_RECORD + 1)


@pytest.mark.parametrize(("codec", "module"), [("zstd", "zstandard"), ("lz4", "lz4.frame")])
def test_missing_compression(codec: str, module: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(ValueError, match="install"):
        _expand(codec, b"", 0)


@pytest.mark.parametrize("version", [1, 2])
def test_tlog(tmp_path: Path, version: int) -> None:
    mav = pytest.importorskip(f"pymavlink.dialects.v{version}0.ardupilotmega")
    sender = mav.MAVLink(None, srcSystem=2, srcComponent=3)
    payload = sender.heartbeat_encode(1, 2, 3, 4, 5).pack(sender)
    us = 1700000000000001
    raw = struct.pack(">Q", us) + payload
    path = tmp_path / "vehicle.tlog"
    path.write_bytes(raw)
    (sample,) = read(path)
    assert sample.topic == "/mavlink/2/3/HEARTBEAT"
    assert sample.time_ns == us * 1000
    assert sample.values["custom_mode"] == 4
    for bad in (raw[:4], raw[:10], raw[:-1], raw[:-1] + bytes([raw[-1] ^ 1]), bytes(len(raw))):
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            list(read(path))


def test_missing_dialect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pymavlink.dialects.v20", None)
    with pytest.raises(ValueError, match="install"):
        list(read(tmp_path / "flight.tlog"))


def fmt(codes: bytes = b"QLc", columns: bytes = b"TimeUS,Lat,Alt", size: int = 17) -> bytes:
    return b"\xa3\x95\x80" + struct.pack("<BB4s16s64s", 1, size, b"GPS", codes, columns)


DATA = b"\xa3\x95\x01" + struct.pack("<Qih", 123456789, 123456789, -350)


@pytest.mark.parametrize(("time_field", "factor"), [(b"TimeUS", 1000), (b"TimeMS", 1000000)])
def test_dataflash(tmp_path: Path, time_field: bytes, factor: int) -> None:
    path = tmp_path / "vehicle.BIN"
    path.write_bytes(fmt(columns=time_field + b",Lat,Alt") + DATA)
    (row,) = read(path)
    assert row.topic == "/dataflash/GPS"
    assert row.time_ns == 123456789 * factor
    assert row.values["Lat"] == 12.3456789 and row.values["Alt"] == -3.5


@pytest.mark.parametrize(
    "raw",
    [
        b"bad",
        DATA,
        fmt()[:-1],
        fmt() + DATA[:-1],
        fmt() + DATA + b"\xa3",
        fmt(size=10),
        fmt(codes=b"Q?f"),
        fmt(columns=b"TimeUS,Lat,Lat"),
        fmt(columns=b"TimeUS,Lat"),
        fmt(columns=b"Clk,Lat,Alt") + DATA,
    ],
)
def test_bad_dataflash(tmp_path: Path, raw: bytes) -> None:
    path = tmp_path / "bad.bin"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        list(read(path))


def test_zstd_streaming_encoder() -> None:
    zstd = pytest.importorskip("zstandard")
    data = bytes(524288)
    payload = zstd.ZstdCompressor(write_content_size=False).compress(data)
    assert _expand("zstd", payload, len(data)) == data
