"""Bounded CDR1 prefix decoding for known header-first ROS 2 message types."""

from __future__ import annotations

import math
import struct

from ..model import SEC, Sample

IMU = "sensor_msgs/msg/Imu"
ODOM = "nav_msgs/msg/Odometry"
GPS = "sensor_msgs/msg/NavSatFix"
HEADER_FIRST = {
    IMU,
    ODOM,
    GPS,
    "std_msgs/msg/Header",
    "nav_msgs/msg/Path",
    *(
        "sensor_msgs/msg/" + item
        for item in (
            "Image",
            "CompressedImage",
            "CameraInfo",
            "PointCloud2",
            "LaserScan",
            "MagneticField",
            "JointState",
            "Range",
            "BatteryState",
            "Temperature",
            "FluidPressure",
            "TimeReference",
            "MultiEchoLaserScan",
        )
    ),
    *(
        "geometry_msgs/msg/" + item
        for item in (
            "TwistStamped",
            "PoseStamped",
            "PoseWithCovarianceStamped",
            "TransformStamped",
            "PointStamped",
            "Vector3Stamped",
            "QuaternionStamped",
            "AccelStamped",
            "WrenchStamped",
        )
    ),
}
PREFIX = 4096


class Cursor:
    def __init__(self, data: bytes):
        if data[:2] not in (b"\0\0", b"\0\1") or len(data) < 4:
            raise ValueError("unsupported CDR encapsulation")
        self.endian = "<" if data[1] else ">"
        self.data = memoryview(data)[4:]
        self.pos = 0

    def unpack(self, fmt: str, alignment: int) -> tuple:
        self.pos += -self.pos % alignment
        fmt = self.endian + fmt
        parts = struct.unpack_from(fmt, self.data, self.pos)
        self.pos += struct.calcsize(fmt)
        return parts

    def string(self) -> str:
        (length,) = self.unpack("I", 4)
        end = self.pos + length
        if not length or end > len(self.data) or self.data[end - 1]:
            raise ValueError("invalid or oversized string")
        raw = self.data[self.pos : end - 1]
        self.pos = end
        return bytes(raw).decode("utf-8")


def decode(
    topic: str, kind: str, encoding: str, time_ns: int, size: int, data: bytes
) -> Sample:
    """Keep recorder evidence when header or selected measurements cannot be decoded."""
    if encoding != "cdr" or kind not in HEADER_FIRST:
        return Sample(topic, time_ns, size=size, kind=kind)
    stamp = frame = None
    values: dict[str, float] = {}
    error = ""
    try:
        cur = Cursor(data)
        sec, ns = cur.unpack("iI", 4)
        if ns >= SEC:
            raise ValueError("invalid nanoseconds")
        frame = cur.string()
        stamp = sec * SEC + ns
        if kind == IMU:
            fields = cur.unpack("37d", 8)
            values.update(
                zip(
                    ["qx", "qy", "qz", "qw", "wx", "wy", "wz", "ax", "ay", "az"],
                    fields[:4] + fields[13:16] + fields[25:28],
                )
            )
            values["orientation_cov0"] = fields[4]
        elif kind == ODOM:
            cur.string()
            fields = cur.unpack("85d", 8)
            values.update(
                zip(
                    ["x", "y", "z", "qx", "qy", "qz", "qw", "vx", "vy", "vz", "wx", "wy", "wz"],
                    fields[:7] + fields[43:49],
                )
            )
        elif kind == GPS:
            (status,) = cur.unpack("b", 1)
            cur.unpack("H", 2)
            values["status"] = status
            values.update(zip(("lat", "lon", "alt"), cur.unpack("3d", 8)))
            # NavSatFix permits NaN altitude when height is unavailable.
            if math.isnan(values["alt"]):
                del values["alt"]
        if any(not math.isfinite(v) for v in values.values()):
            values = {k: v for k, v in values.items() if math.isfinite(v)}
            error = "nonfinite measurement"
    except (struct.error, ValueError):
        error = "invalid or unsupported CDR prefix"
    return Sample(topic, time_ns, stamp, size, kind, frame, values, error)
