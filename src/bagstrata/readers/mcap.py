"""Sequential MCAP data-section reader for ROS 2 recordings."""

from __future__ import annotations

import hashlib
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


def _check_frame(payload: bytes, pos: int, checksum: bool) -> None:
    """Check exactly one Zstandard frame when its size is unknown or zero.

    Some codec versions ignore allow_extra_data for these sizes. Inspect only
    the frame boundaries (RFC 8878 section 3.1.1.2). The decoder checks contents.
    """
    while pos + 3 <= len(payload):
        block = int.from_bytes(payload[pos : pos + 3], "little")
        pos += 3
        # A run-length encoded block stores its repeated byte just once.
        pos += 1 if (block >> 1) & 3 == 1 else block >> 3
        if block & 1:
            if pos + (4 if checksum else 0) == len(payload):
                return
            break
    raise ValueError("incomplete or trailing MCAP zstd compression data")


def _expand(codec: str, payload: bytes, expected: int) -> bytes:
    if expected > MAX_RECORD:
        raise ValueError("MCAP expanded chunk exceeds 128 MiB")
    if not codec:
        return payload
    try:
        if codec == "zstd":
            import zstandard

            try:
                size = zstandard.frame_content_size(payload)
                params = zstandard.get_frame_parameters(payload)
                if params.window_size > MAX_RECORD:
                    raise ValueError("excessive MCAP compression window")
                if size not in (-1, expected):
                    raise ValueError("MCAP compression size mismatch")
                if size <= 0:
                    _check_frame(
                        payload, zstandard.frame_header_size(payload), params.has_checksum
                    )
                return zstandard.ZstdDecompressor(max_window_size=MAX_RECORD).decompress(
                    payload, max_output_size=expected + 1, allow_extra_data=False
                )
            except zstandard.ZstdError as exc:
                raise ValueError("invalid MCAP zstd compression") from exc
        if codec == "lz4":
            from lz4.frame import LZ4FrameDecompressor

            decoder = LZ4FrameDecompressor()
            try:
                raw = decoder.decompress(payload, max_length=expected + 1)
            except RuntimeError as exc:
                raise ValueError("invalid MCAP lz4 compression") from exc
            if not decoder.eof or decoder.unused_data:
                raise ValueError("incomplete or trailing MCAP lz4 compression data")
            return raw
    except ImportError as exc:
        raise ValueError("install bagstrata[compression] for MCAP compression") from exc
    raise ValueError(f"unsupported MCAP compression {codec!r}")


def _records(stream: BinaryIO, nested: bool = False) -> Iterator[tuple[int, io.BytesIO]]:
    """Expand one chunk at a time and verify its optional uncompressed CRC."""
    checksum = zlib.crc32(MAGIC)
    need_header = not nested
    while True:
        tag = stream.read(1)
        if not tag and nested:
            return
        if not tag:
            raise ValueError("MCAP missing Data End")
        if need_header != (tag == b"\x01"):
            raise ValueError("missing or repeated MCAP header")
        need_header = False
        raw_size = _take(stream, 8)
        (size,) = struct.unpack("<Q", raw_size)
        body = io.BytesIO(_take(stream, size))
        if tag == b"\x0f":
            if nested or size != 4:
                raise ValueError("invalid MCAP Data End")
            (stored,) = struct.unpack("<I", body.read())
            if stored and stored != checksum:
                raise ValueError("MCAP data section CRC mismatch")
            return
        if not nested:
            checksum = zlib.crc32(body.getbuffer(), zlib.crc32(tag + raw_size, checksum))
        if tag == b"\x01":
            _text(body)
            _text(body)
            continue
        if tag == b"\x02":
            raise ValueError("unexpected MCAP footer before Data End")
        if tag != b"\x06":
            yield tag[0], body
            body.close()
            continue
        if nested:
            raise ValueError("nested MCAP chunk")
        _, _, expected, crc = struct.unpack("<QQQI", _take(body, 28))
        codec = _text(body)
        (length,) = struct.unpack("<Q", _take(body, 8))
        payload = _expand(codec, _take(body, length), expected)
        body.close()
        if len(payload) != expected or (crc and zlib.crc32(payload) != crc):
            raise ValueError("MCAP chunk size or CRC mismatch")
        with io.BytesIO(payload) as inner:
            del payload
            yield from _records(inner, True)


def read_mcap(path: Path) -> Iterator[Sample]:
    """Use log time as recorder time and decode sensor stamps only from CDR."""
    schemas = {0: ""}
    channels: dict[int, tuple[str, str, str]] = {}
    definitions: dict[tuple[int, int], bytes] = {}
    with path.open("rb") as stream:
        if stream.read(8) != MAGIC:
            raise ValueError("invalid MCAP magic")
        stream.seek(-8, 2)
        if stream.read(8) != MAGIC:
            raise ValueError("MCAP missing trailing magic")
        if stream.tell() < 37:
            raise ValueError("missing MCAP footer")
        footer = stream.seek(-37, 2)
        if _take(stream, 9) != struct.pack("<BQ", 2, 20):
            raise ValueError("invalid MCAP footer")
        summary, offsets, _ = struct.unpack("<QQI", _take(stream, 20))
        if summary > footer or (offsets and not summary <= offsets <= footer):
            raise ValueError("invalid MCAP summary bounds")
        stream.seek(8)
        for tag, body in _records(stream):
            if tag in (3, 4):
                (identifier,) = struct.unpack("<H", _take(body, 2))
                # Key by record type too. Schema and channel IDs have separate namespaces.
                digest = hashlib.sha256(body.getbuffer()).digest()
                if definitions.setdefault((tag, identifier), digest) != digest:
                    raise ValueError("conflicting MCAP schema or channel definition")
            if tag == 3:
                schema = identifier
                name = _text(body)
                _text(body)
                (length,) = struct.unpack("<I", _take(body, 4))
                if length > body.getbuffer().nbytes - body.tell():
                    raise ValueError("truncated MCAP schema")
                if schema == 0:
                    raise ValueError("invalid or conflicting MCAP schema ID")
                schemas[schema] = name
            elif tag == 4:
                channel = identifier
                (schema,) = struct.unpack("<H", _take(body, 2))
                if schema not in schemas:
                    raise ValueError("unknown MCAP schema")
                definition = _text(body), schemas[schema], _text(body)
                (length,) = struct.unpack("<I", _take(body, 4))
                metadata = io.BytesIO(_take(body, length))
                while metadata.tell() < length:
                    _text(metadata)
                    _text(metadata)
                channels[channel] = definition
            elif tag == 5:
                channel, _, time_ns, _ = struct.unpack("<HIQQ", _take(body, 22))
                if channel not in channels:
                    raise ValueError("unknown MCAP channel")
                size = body.getbuffer().nbytes - 22
                yield decode(*channels[channel], time_ns, size, body.read(PREFIX))
        if stream.tell() != (summary or footer):
            raise ValueError("MCAP Data End disagrees with footer")
