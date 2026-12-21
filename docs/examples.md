# Five reproducible investigations

Run the following from a fresh working directory with Bagstrata installed.
All inputs here are synthetic. No vehicle or ROS installation is required.
Use a separate directory on each run because demo and HTML outputs are exclusive.

## 1. ROS 2 time alignment

```bash
bagstrata demo flight.db3 > profile.json
bagstrata demo clean.db3 --clean > clean-profile.json
bagstrata analyze flight.db3 --profile profile.json --memory-mb 16 --progress --html report.html --fail-on never
bagstrata align flight.db3 --source /odom --target /imu --tolerance-ns 8000000 > alignment.json
bagstrata align clean.db3 --source /odom --target /imu --tolerance-ns 10000000 --method linear --field az > accel.json
```

The profile counts two of 387 odometry samples outside 8 ms. Inspect
alignment.json for the unmatched source times. Header offsets and nearest
temporal matches alone cannot identify a faulty oscillator.

## 2. LiDAR and IMU interruption

Use a deterministic recorder timeline with a shared pause and a later
external navigation interruption. This models timing only.

```python
from pathlib import Path

with Path("robot.csv").open("x", encoding="utf-8") as stream:
    print("time_ns,topic,stamp_ns", file=stream)
    for i in range(3000):
        t = i * 10_000_000
        for topic, step in [("/imu", 1), ("/lidar", 10), ("/external_nav", 5)]:
            if i % step:
                continue
            if topic != "/external_nav" and 500 <= i < 570:
                continue
            if topic == "/external_nav" and 1200 <= i < 1280:
                continue
            print(f"{t},{topic},{t}", file=stream)
```

```bash
bagstrata incidents robot.csv --topic /imu --topic /lidar > overlaps.json
bagstrata investigate robot.csv --incident 1 --pre 0.25 --post 0.25 --export context.jsonl
```

The LiDAR and IMU gap intervals overlap from 4.99 to 5.70 s. Check independent
recorder health and transport logs before attributing this to a device.

## 3. Compare flight tests

```bash
bagstrata compare clean.db3 flight.db3 --profile profile.json > delta.json
bagstrata compare clean.db3 flight.db3 clean.db3 --html trials.html --profile profile.json > history.json
```

The IMU maximum gap increases by 600 ms in the first candidate. Switch
metrics in trials.html to inspect rate and distribution changes.

## 4. Gate telemetry changes in CI

```bash
printf '%s\n' '{"max_gap_ms":20,"rate_hz_pct":5}' > limits.json
bagstrata compare clean.db3 flight.db3 --thresholds limits.json > verdict.json || test "$?" = 1
```

The faulty run returns 1. The shell accepts that expected result for this
exercise. In GitHub Actions let the exit status fail the step. For example,
add this after installation and provision equivalent inputs on the runner.

```yaml
- name: Compare telemetry to approved baseline
  run: bagstrata compare clean.db3 flight.db3 --thresholds limits.json > verdict.json
```

## 5. Investigate external navigation

```bash
bagstrata extract robot.csv --start 10 --end 25 --topic /external_nav > navigation.jsonl
bagstrata analyze navigation.jsonl --check gaps --html navigation.html
bagstrata investigate robot.csv --incident 2 --pre 1 --post 1 --export nav-context.jsonl
```

The navigation stream has a gap from 11.95 to 12.80 s. The context contains
other streams too. Continuous IMU traffic in this interval is useful evidence
when comparing sensor and recorder logs. This example uses the existing
recorder-gap detector.
