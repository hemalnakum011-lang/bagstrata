# Recording adapters and validation

The core reads SQLite, JSON Lines, CSV, uncompressed MCAP and a timestamped
subset of ArduPilot DataFlash. Add codecs and the MAVLink dialect as needed.

```bash
python -m pip install '.[compression,flight]'
bagstrata analyze vehicle.tlog
bagstrata export vehicle.BIN > build/vehicle.jsonl
```

File extensions are case insensitive. Supply one format per directory, in
natural filename order. An error in a later part can follow valid exported
rows. Check the command exit status before consuming an export. Files may
include vehicle identifiers and exact locations. Keep them private.

## CSV

Use UTF-8, a comma separator and a single header. Each row requires integer
`time_ns`. Optional `stamp_ns` is an integer or blank. Omit the entire
`topic` column to use the file stem. Other columns are finite numeric signals.
A blank signal means missing. CSV exports into normalized JSONL carry size
zero because there is no binary payload.

```csv
time_ns,stamp_ns,topic,ax,ay
1700000000000000001,1700000000000000000,/imu,0.1,-0.3
1700000000010000001,,/imu,0.2,
```

## MCAP

Use `[compression]` for single-frame Zstandard and LZ4 chunks. The 128 MiB
record limit applies separately to compressed records and expanded chunks.
Budget additional memory for both buffers. The reader checks chunk length, schema and channel definitions, footer
boundaries and optional chunk and data-section CRCs. Summary indexes,
summary CRCs and arbitrary schema decoding are outside scope. Only supported ROS 2 CDR messages supply header fields.

## Flight logs

- `.tlog` expects unsigned big-endian Unix microseconds followed by a MAVLink
  1 or 2 frame. The `[flight]` extra provides the pymavlink ardupilotmega
  dialect and packet CRC checks. Unset `MAV_IGNORE_CRC` before loading
  the dialect. If its parser has disabled CRC validation the reader stops. Topics use
  `/mavlink/<system>/<component>/<message>`. The clock retains the raw prefix,
  whose low two bits may encode a link ID. Packet signatures are not
  authenticated. Raw serial byte streams have no such timestamp prefix.
- `.BIN` requires binary DataFlash FMT definitions before data, followed by
  records whose first field is unsigned 32- or 64-bit TimeUS or TimeMS.
  FMT records define layouts and produce no samples. Topics use
  `/dataflash/<message>`. This is boot-relative time. No wrap correction
  is applied. The reader scales c/C/e/E by 0.01 and L by 1e-7. Additional
  unit metadata and sensor instance separation are outside scope.
- Both readers expose finite scalar fields only. No header stamp is invented.
  Configure gap checks on these timestamps. Cross-domain comparisons require
  independent time correspondences. Neither reader tries to recover from a
  corrupt frame by searching for another magic byte.

## External evidence

Single Linux x86-64 runs on CPython 3.10.12. Elapsed seconds cover
`analyze(read(path))` with default checks, measured with `time.perf_counter`.
Peak RSS in KiB is the fresh process high-water mark from `resource.getrusage`
including imports. These are fixture measurements, not field accuracy claims.

| Input | Bytes analyzed | Samples | Topics | Seconds | Peak KiB | Findings |
|---|---:|---:|---:|---:|---:|---|
| topics_and_services.db3 | 45,056 | 13 | 2 | 0.00148 | 27,912 | 2 gaps |
| topics_and_services.mcap | 19,039 | 13 | 2 | 0.00121 | 27,560 | 2 gaps |
| test.BIN complete prefix | 65,512 | 1,599 | 46 | 0.01673 | 28,736 | 222 gaps, 1 shared gap |
| flight.tlog complete prefix | 5,865,441 | 163,851 | 39 | 3.11533 | 177,448 | 829 gaps, 1,222 shared gaps |

[ROS 2 rosbag2_cpp test bags](https://github.com/ros2/rosbag2/tree/9bdae6aa8b5790cebf898950d0daa96a0c2f5fdc/rosbag2_cpp/test/rosbag2_cpp/bags)
are from an [Apache-2.0 package](https://github.com/ros2/rosbag2/blob/9bdae6aa8b5790cebf898950d0daa96a0c2f5fdc/rosbag2_cpp/package.xml).
Every ordered topic, recorder timestamp and byte count matched the Python
MCAP reader in file order or an independent SQLite JOIN ordered by message
ID, respectively. The recordings have different rows. They are not an
equivalent pair.

The public pymavlink [BIN](https://github.com/ArduPilot/pymavlink/blob/9c0d4c997fbe26e9a9d09b08f6122379018eda8b/tests/test.BIN)
and [TLOG](https://github.com/ArduPilot/pymavlink/blob/9c0d4c997fbe26e9a9d09b08f6122379018eda8b/generator/swift/Tests/MAVLinkTests/Testdata/flight.tlog)
fixtures are truncated at 65,536 and 5,865,472 bytes respectively. Both
originals raised errors. For comparison only, use separate copies cut at
the byte counts in the table. Per-message-type counts matched pymavlink
2.4.50 DFReader_binary excluding FMT, and mavutil.mavlink_connection,
respectively. MAVLink shares the dialect decoder, so this checks framing
and counts, not independent field interpretation. The [license file](https://github.com/ArduPilot/pymavlink/blob/9c0d4c997fbe26e9a9d09b08f6122379018eda8b/COPYING)
describes (L)GPL v3 and a generated-code exception. No separate data
license was confirmed. No recordings are redistributed.

A gap is an interval exceeding the heuristic threshold. Event-driven
messages and multiplexed sources can legitimately have such intervals.
No ground truth for actual packet loss, real flight status, LiDAR or
camera synchronization was established by these fixtures.

For synthetic cross-checks, install `.[dev,validation,compression,flight]`
and run `python -m pytest tests/test_formats.py`. This includes MCAP files
from the upstream writer, MAVLink v1/v2 packet builders, hand-packed
DataFlash records, and CSV/JSONL equivalence beyond signed 64-bit time.
