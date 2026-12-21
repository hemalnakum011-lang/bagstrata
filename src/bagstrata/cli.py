"""Command-line tools for reproducible bag investigations."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from . import analyze, compare, discover, read, render
from .demo import PROFILE, demo
from .model import Profile
from .readers import unique_keys


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bagstrata", description="Offline ROS 2 timing analysis"
    )
    parser.add_argument("--version", action="version", version=version("bagstrata"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("checks", help="list detectors")
    fixture = commands.add_parser(
        "demo", help="write a synthetic .db3 and print its JSON profile"
    )
    fixture.add_argument("path", type=Path)
    fixture.add_argument("--clean", action="store_true", help="omit injected faults")
    export = commands.add_parser("export", help="stream normalized samples to stdout as JSONL")
    export.add_argument("path")
    diff = commands.add_parser("compare", help="show JSON metric deltas, second minus first")
    diff.add_argument("baseline")
    diff.add_argument("path")
    scan = commands.add_parser("analyze", help="inspect a recording or bag directory")
    scan.add_argument("path")
    for command in (scan, diff):
        command.add_argument("--profile", type=Path, help="JSON timing budgets")
        command.add_argument(
            "--check", action="append", dest="checks", help="select detector, repeatable"
        )
    scan.add_argument("--html", type=Path, help="create a new offline HTML report")
    scan.add_argument("--json", action="store_true", help="print a JSON report")
    scan.add_argument("--fail-on", choices=("warning", "error", "never"), default="error")
    return parser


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
        if args.command == "export":
            for sample in read(args.path):
                print(json.dumps(asdict(sample), allow_nan=False))
            return 0
        config = Profile()
        if args.profile:
            config = Profile.parse(
                json.loads(
                    args.profile.read_text(encoding="utf-8"), object_pairs_hook=unique_keys
                )
            )
        report = analyze(read(args.path), config, checks=args.checks)
        if args.command == "compare":
            baseline = analyze(read(args.baseline), config, checks=args.checks)
            print(json.dumps(compare(baseline, report), indent=2))
            return 0
        if args.html:
            with args.html.open("x", encoding="utf-8") as output:
                output.write(render.html(report))
        print(
            json.dumps(report.to_dict(), allow_nan=False) if args.json else render.text(report)
        )
        return int(report.failed(args.fail_on))
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        print(f"bagstrata: {exc}", file=sys.stderr)
        return 2
