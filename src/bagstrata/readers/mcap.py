"""Sequential MCAP data-section reader for uncompressed ROS 2 recordings."""

from __future__ import annotations

import io
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from ..model import Sample
from .cdr import PREFIX, decode

MAGIC = b"\x89MCAP0\r\n"
MAX_RECORD = 128 * 1024 * 1024


def _take(stream: BinaryIO, n: int) -> bytes:
    if n > MAX_RECORD:
        raise ValueError("MCAP record exceeds 128 MiB")
    data = stream.read(n)
    if len(data) != n:
        raise ValueError("truncated MCAP record")
    return data


def _text(stream: BinaryIO) -> str:
    (length,) = struct.unpack("<I", _take(stream, 4))
    return _take(stream, length).decode("utf-8")


def _records(stream: BinaryIO, nested: bool = False) -> Iterator[tuple[int, io.BytesIO]]:
    """Expand one chunk at a time and verify its optional uncompressed CRC."""
    while True:
        tag = stream.read(1)
        if not tag and nested:
            return
        if not tag:
            raise ValueError("MCAP missing Data End")
        (size,) = struct.unpack("<Q", _take(stream, 8))
        body = io.BytesIO(_take(stream, size))
        if tag == b"\x0f":
            if nested or size != 4:
                raise ValueError("invalid MCAP Data End")
            return
        if tag != b"\x06":
            yield tag[0], body
            continue
        if nested:
            raise ValueError("nested MCAP chunk")
        _, _, expected, crc = struct.unpack("<QQQI", _take(body, 28))
        codec = _text(body)
        if codec:
            raise ValueError(f"unsupported MCAP compression {codec!r}, export uncompressed")
        (length,) = struct.unpack("<Q", _take(body, 8))
        payload = _take(body, length)
        if length != expected or (crc and zlib.crc32(payload) != crc):
            raise ValueError("MCAP chunk size or CRC mismatch")
        yield from _records(io.BytesIO(payload), True)


def read_mcap(path: Path) -> Iterator[Sample]:
    """Use log time as recorder time and decode sensor stamps only from CDR."""
    schemas = {0: ""}
    channels: dict[int, tuple[str, str, str]] = {}
    with path.open("rb") as stream:
        if stream.read(8) != MAGIC:
            raise ValueError("invalid MCAP magic")
        stream.seek(-8, 2)
        if stream.read(8) != MAGIC:
            raise ValueError("MCAP missing trailing magic")
        stream.seek(8)
        for tag, body in _records(stream):
            if tag == 3:
                (schema,) = struct.unpack("<H", _take(body, 2))
                name = _text(body)
                if schema == 0 or schemas.setdefault(schema, name) != name:
                    raise ValueError("invalid or conflicting MCAP schema ID")
            elif tag == 4:
                channel, schema = struct.unpack("<HH", _take(body, 4))
                if schema not in schemas:
                    raise ValueError("unknown MCAP schema")
                definition = _text(body), schemas[schema], _text(body)
                if channels.setdefault(channel, definition) != definition:
                    raise ValueError("conflicting MCAP channel ID")
            elif tag == 5:
                channel, _, time_ns, _ = struct.unpack("<HIQQ", _take(body, 22))
                if channel not in channels:
                    raise ValueError("unknown MCAP channel")
                size = body.getbuffer().nbytes - 22
                yield decode(*channels[channel], time_ns, size, body.read(PREFIX))
