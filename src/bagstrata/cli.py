"""Command-line tools for reproducible bag investigations."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from importlib.metadata import version
from pathlib import Path
from typing import Any

from . import analyze, compare, discover, read, render
from .alignment import align, fit_clock
from .demo import PROFILE, demo
from .incidents import extract, incidents
from .model import SEC, Profile, Report, Sample
from .readers import unique_keys
from .regression import comparison_html, distribution, history
from .storage import select_samples


def _seconds(value: str) -> int:
    try:
        seconds = Decimal(value)
        if not seconds.is_finite() or not 0 <= seconds <= 10**11:
            raise ValueError
        ns = seconds * SEC
        if ns != int(ns) or Decimal(int(ns)) / SEC != seconds:
            raise ValueError
        return int(ns)
    except (ValueError, InvalidOperation) as exc:
        raise argparse.ArgumentTypeError(
            "expected nonnegative seconds to ns precision"
        ) from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bagstrata", description="Offline telemetry analysis")
    parser.add_argument("--version", action="version", version=version("bagstrata"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("checks", help="list detectors")
    fixture = commands.add_parser("demo", help="write synthetic .db3 and print profile")
    fixture.add_argument("path", type=Path)
    fixture.add_argument("--clean", action="store_true", help="omit injected faults")
    export = commands.add_parser("export", help="stream normalized JSONL")
    window = commands.add_parser("extract", help="export relative window as JSONL")
    for arg in ("--start", "--end"):
        window.add_argument(arg, type=_seconds, required=True, metavar="SECONDS")
    diff = commands.add_parser("compare", help="compare candidates against a baseline")
    diff.add_argument("baseline")
    diff.add_argument("path", nargs="+")
    diff.add_argument("--thresholds", type=Path, help="regression limits JSON")
    diff.add_argument(
        "--history", action="store_true", help="include distributions and verdict"
    )
    scan = commands.add_parser("analyze", help="inspect a recording or bag directory")
    listing = commands.add_parser("incidents", help="group related findings")
    detail = commands.add_parser("investigate", help="inspect one incident")
    detail.add_argument("--incident", type=int, required=True)
    detail.add_argument("--export", type=Path, help="save incident samples as new JSONL")
    for arg in ("--pre", "--post"):
        detail.add_argument(arg, type=_seconds, default=0, metavar="SECONDS")
    for cmd in (listing, detail):
        cmd.add_argument("--gap", type=_seconds, default=0, metavar="SECONDS")
    sync = commands.add_parser("align", help="match source samples to a target stream")
    sync.add_argument("--source", required=True)
    sync.add_argument("--target", required=True)
    sync.add_argument(
        "--method", choices=["nearest", "previous", "next", "linear"], default="nearest"
    )
    sync.add_argument(
        "--field", action="append", default=[], help="continuous field for linear"
    )
    sync.add_argument("--tolerance-ns", type=int, required=True)
    sync.add_argument("--anchors", type=Path, help="JSON array of [target_ns,source_ns] pairs")
    for domain in ("--source-domain", "--target-domain"):
        sync.add_argument(domain, choices=["record", "stamp"], default="stamp")
    for command in (scan, listing, detail, diff, export, window, sync):
        if command is not diff:
            command.add_argument("path")
        if command is not sync:
            command.add_argument("--topic", action="append", help="filter topic, repeatable")
        command.add_argument("--progress", action="store_true", help="row counts to stderr")
        if command is not window:
            command.add_argument(
                "--start-ns", type=int, help="absolute recorder time, inclusive"
            )
            command.add_argument("--end-ns", type=int, help="absolute recorder time, inclusive")
    for command in (scan, diff, listing, detail):
        command.add_argument("--profile", type=Path, help="JSON timing budgets")
        command.add_argument(
            "--check", action="append", dest="checks", help="select detector, repeatable"
        )
        command.add_argument(
            "--memory-mb", type=int, help="use temporary SQLite with this cache in MiB"
        )
        command.add_argument("--temp-dir", help="parent for disposable SQLite index")
    for cmd in (scan, diff):
        cmd.add_argument("--html", type=Path, help="create a new offline HTML report")
    scan.add_argument("--json", action="store_true", help="print a JSON report")
    scan.add_argument("--fail-on", choices=("warning", "error", "never"), default="error")
    return parser


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def _rows(args: argparse.Namespace, path: str, progress: bool = True) -> Iterator[Sample]:
    return select_samples(
        read(path),
        topics=getattr(args, "topic", None),
        start_ns=getattr(args, "start_ns", None),
        end_ns=getattr(args, "end_ns", None),
        progress=(lambda n: print(f"{n} rows scanned", file=sys.stderr))
        if args.progress and progress
        else None,
    )


def _write(path: Path, content: Iterable[str]) -> None:
    stream = path.open("x", encoding="utf-8")
    try:
        with stream:
            stream.writelines(content)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _lines(rows: Iterable[Sample]) -> Iterator[str]:
    for row in rows:
        yield json.dumps(asdict(row), allow_nan=False) + "\n"


def _align(args: argparse.Namespace) -> int:
    pairs = _load(args.anchors) if args.anchors else None
    if args.anchors and (
        not isinstance(pairs, list) or any(not isinstance(p, list) for p in pairs)
    ):
        raise ValueError("expected array of clock pairs")
    clock = fit_clock(pairs) if pairs is not None else None
    source, target = [], []
    if args.source == args.target:
        raise ValueError("select distinct topics")
    for row in _rows(args, args.path):
        if row.topic == args.source:
            source.append(row)
        elif row.topic == args.target:
            target.append(row)
    if not source or not target:
        raise ValueError("missing source or target")
    result = align(
        source,
        target,
        tolerance_ns=args.tolerance_ns,
        method=args.method,
        source_domain=args.source_domain,
        target_domain=args.target_domain,
        clock=clock,
        fields=args.field,
    )
    calibration = {**asdict(clock), "drift_ppm": clock.drift_ppm} if clock else None
    print(json.dumps({"schema": 1, "clock": calibration, **asdict(result)}, allow_nan=False))
    return 0


def _compare(args: argparse.Namespace, config: Profile) -> int:
    def run(path: str) -> Report:
        return analyze(
            _rows(args, path),
            config,
            checks=args.checks,
            memory_mb=args.memory_mb,
            temp_dir=args.temp_dir,
        )

    old = run(args.baseline)
    if len(args.path) == 1 and not (args.history or args.thresholds or args.html):
        print(json.dumps(compare(old, run(args.path[0])), indent=2))
        return 0
    limits = _load(args.thresholds) if args.thresholds else {}
    if not isinstance(limits, dict) or (args.thresholds and not limits):
        raise ValueError("expected nonempty threshold object")
    hist = {p: distribution(_rows(args, p, False)) for p in [args.baseline, *args.path]}
    result = history(
        old,
        ((p, run(p)) for p in args.path),
        baseline_name=args.baseline,
        thresholds=limits,
        histograms=hist,
    )
    if args.html:
        _write(args.html, [comparison_html(result)])
    print(json.dumps(result, allow_nan=False))
    return int(not result["passed"])


def _investigate(args: argparse.Namespace, report: Report) -> None:
    windows = incidents(report, args.gap)
    if args.command == "incidents":
        print(
            json.dumps(
                {
                    "schema": 1,
                    "incidents": windows,
                    "findings": [asdict(f) for f in report.findings],
                }
            )
        )
        return
    if not 1 <= args.incident <= len(windows):
        raise ValueError("unknown incident ID")
    item = windows[args.incident - 1]
    start, end = item["start_ns"] - args.pre, item["end_ns"] + args.post
    if args.export:
        if args.export.resolve().parent == Path(args.path).resolve():
            raise ValueError("export outside the recording directory")
        _write(args.export, _lines(extract(_rows(args, args.path, False), start, end)))
    print(
        json.dumps(
            {
                "schema": 1,
                "incident": item,
                "window_ns": [start, end],
                "sequence": [
                    {"index": i, **asdict(report.findings[i])} for i in item["indices"]
                ],
            }
        )
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "checks":
            for name, detector in sorted(discover().items()):
                print(f"{name}: {detector.summary}")
            return 0
        if args.command == "demo":
            demo(args.path, clean=args.clean)
            print(json.dumps(PROFILE, indent=2))
            return 0
        if args.command == "align":
            return _align(args)
        if args.command in ("export", "extract"):
            rows = _rows(args, args.path)
            if args.command == "extract":
                origin = min((s.time_ns for s in read(args.path)), default=None)
                if origin is None:
                    raise ValueError("empty recording")
                rows = extract(rows, origin + args.start, origin + args.end)
            sys.stdout.writelines(_lines(rows))
            return 0
        config = Profile.parse(_load(args.profile)) if args.profile else Profile()
        if args.command == "compare":
            return _compare(args, config)
        report = analyze(
            _rows(args, args.path),
            config,
            checks=args.checks,
            memory_mb=args.memory_mb,
            temp_dir=args.temp_dir,
        )
        if args.command in ("incidents", "investigate"):
            _investigate(args, report)
            return 0
        if args.html:
            _write(args.html, [render.html(report, _rows(args, args.path, False))])
        print(
            json.dumps(report.to_dict(), allow_nan=False) if args.json else render.text(report)
        )
        return int(report.failed(args.fail_on))
    except KeyboardInterrupt:
        print("bagstrata: interrupted", file=sys.stderr)
        return 130
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        print(f"bagstrata: {exc}", file=sys.stderr)
        return 2
