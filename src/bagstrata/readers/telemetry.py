"""Strict delimited telemetry, MAVLink timestamped packets and DataFlash records."""

from __future__ import annotations

import csv
import math
import struct
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from ..model import Sample


def read_csv(path: Path) -> Iterator[Sample]:
    """One integer time_ns per row, optional topic/stamp_ns and finite numeric columns."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            keys = next(reader, [])
            if (
                "time_ns" not in keys
                or len(set(keys)) != len(keys)
                or any(not k.strip() for k in keys)
            ):
                raise ValueError("expected distinct CSV headers including time_ns")
            for row in reader:
                if len(keys) != len(row):
                    raise ValueError("wrong CSV column count")
                fields = dict(zip(keys, row))
                topic = fields.pop("topic", path.stem)
                time = int(fields.pop("time_ns"))
                stamp = fields.pop("stamp_ns", "")
                values = {k: float(v) for k, v in fields.items() if v}
                yield Sample(topic, time, int(stamp) if stamp else None, values=values)
        except (csv.Error, ValueError) as exc:
            raise ValueError(f"{path.name}:{reader.line_num}: {exc}") from exc


def _take(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f"truncated flight record at byte {stream.tell()}")
    return data


def _numeric(fields: dict) -> dict[str, float]:
    return {k: v for k, v in fields.items() if type(v) in (int, float) and math.isfinite(v)}


def read_tlog(path: Path) -> Iterator[Sample]:
    """Decode a big-endian microsecond prefix followed by a v1 or v2 frame."""
    try:
        from pymavlink.dialects.v10 import ardupilotmega as v1
        from pymavlink.dialects.v20 import ardupilotmega as v2
    except ImportError as exc:
        raise ValueError("install bagstrata[flight] for MAVLink") from exc
    # The v2 dialect pads absent extension fields with zero on v1 packets.
    # Decode by wire version so a missing field stays missing.
    decoder1, decoder2 = v1.MAVLink(None), v2.MAVLink(None)
    if v1.MAVLINK_IGNORE_CRC or v2.MAVLINK_IGNORE_CRC:
        raise ValueError("MAVLink CRC validation disabled: unset MAV_IGNORE_CRC")
    with path.open("rb") as stream:
        while first := stream.read(1):
            time = int.from_bytes(first + _take(stream, 7), "big") * 1000
            head = _take(stream, 3)
            magic, length, flags = head
            if magic == 0xFE:
                size = length + 8
            elif magic == 0xFD and not flags & ~1:
                size = length + 12 + 13 * (flags & 1)
            else:
                raise ValueError("unsupported MAVLink frame or flags")
            packet = bytearray(head + _take(stream, size - 3))
            try:
                if magic == 0xFE:
                    spec = v1.mavlink_map.get(packet[5])
                    if spec is not None and length != spec.unpacker.size:
                        raise ValueError("invalid MAVLink v1 payload length")
                    msg = decoder1.decode(packet)
                else:
                    msg = decoder2.decode(packet)
            except (v1.MAVError, v2.MAVError, struct.error, IndexError) as exc:
                raise ValueError(
                    f"invalid MAVLink packet ending at byte {stream.tell()}"
                ) from exc
            kind = msg.get_type()
            if kind.startswith("UNKNOWN"):
                raise ValueError("unsupported MAVLink dialect or message")
            topic = f"/mavlink/{msg.get_srcSystem()}/{msg.get_srcComponent()}/{kind}"
            yield Sample(topic, time, size=size, kind=kind, values=_numeric(msg.to_dict()))


_CODES = {
    "a": "64s",
    "g": "e",
    "n": "4s",
    "N": "16s",
    "Z": "64s",
    "c": "h",
    "C": "H",
    "e": "i",
    "E": "I",
    "L": "i",
    "M": "b",
}


def _string(data: bytes) -> str:
    return data.partition(b"\0")[0].decode("ascii")


def read_bin(path: Path) -> Iterator[Sample]:
    """Decode FMT-defined binary records with a boot-relative TimeUS or TimeMS."""
    formats: dict[int, tuple[str, str, list[str], struct.Struct]] = {}
    invalid: dict[int, str] = {}
    saw_data = False
    with path.open("rb") as stream:
        while first := stream.read(1):
            if first + _take(stream, 1) != b"\xa3\x95":
                raise ValueError(f"invalid DataFlash sync at byte {stream.tell() - 2}")
            key = _take(stream, 1)[0]
            if key == 128:
                ident, size, label, fmt, columns = struct.unpack(
                    "<BB4s16s64s", _take(stream, 86)
                )
                name, codes, fields = _string(label), _string(fmt), _string(columns).split(",")
                if not name.strip() or any(
                    c not in "bBhHiIfdqQ" and c not in _CODES for c in codes
                ):
                    raise ValueError("unsupported DataFlash FMT")
                spec = struct.Struct("<" + "".join(_CODES.get(c, c) for c in codes))
                if (
                    len(set(fields)) != len(fields)
                    or any(not field.strip() for field in fields)
                    or (
                        ident == 128
                        and (name, codes, fields)
                        != ("FMT", "BBnNZ", ["Type", "Length", "Name", "Format", "Columns"])
                    )
                ):
                    raise ValueError(f"inconsistent DataFlash FMT for {name}")
                if spec.size + 3 != size or len(fields) != len(codes):
                    # Some loggers emit unused, inconsistent FMT declarations.
                    # Never guess a record layout or reuse an earlier definition.
                    reason = f"inconsistent DataFlash FMT for {name} (ID {ident})"
                    if ident == 128:
                        raise ValueError(reason)
                    invalid[ident] = reason
                    continue
                if ident in invalid:
                    raise ValueError(invalid[ident])
                formats[ident] = (name, codes, fields, spec)
                continue
            if key in invalid:
                raise ValueError(invalid[key])
            if key not in formats:
                raise ValueError(f"missing DataFlash FMT for {key}")
            name, codes, fields, spec = formats[key]
            raw = spec.unpack(_take(stream, spec.size))
            scale = {"TimeUS": 1000, "TimeMS": 1000000}.get(fields[0])
            if not scale or type(raw[0]) is not int or codes[0] not in "IQ":
                raise ValueError(f"unsupported DataFlash time field for {name}")
            data = {
                k: v / 100 if c in "cCeE" else v / 10000000 if c == "L" else v
                for k, c, v in zip(fields, codes, raw)
            }
            saw_data = True
            yield Sample(
                f"/dataflash/{name}",
                raw[0] * scale,
                size=spec.size + 3,
                kind=name,
                values=_numeric(data),
            )

    if invalid:
        if not saw_data:
            raise ValueError(next(iter(invalid.values())))
        for reason in invalid.values():
            warnings.warn(f"Unused {reason}", RuntimeWarning, stacklevel=2)
