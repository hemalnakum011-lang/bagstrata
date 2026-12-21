"""Read individual files or naturally ordered parts in a single bag directory."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

from ..model import Sample
from .mcap import read_mcap
from .sqlite import read_db
from .telemetry import read_bin, read_csv, read_tlog


def unique_keys(pairs: list[tuple]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON key")
    return data


def read_jsonl(path: Path) -> Iterator[Sample]:
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            try:
                yield Sample(**json.loads(line, object_pairs_hook=unique_keys))
            except (ValueError, TypeError, OverflowError, RecursionError) as exc:
                raise ValueError(f"{path.name}:{number}: invalid sample: {exc}") from exc


def read(path: str | Path) -> Iterator[Sample]:
    """Read one supported recording. Never combine different formats implicitly."""
    source = Path(path)
    adapters = {
        ".db3": read_db,
        ".mcap": read_mcap,
        ".jsonl": read_jsonl,
        ".csv": read_csv,
        ".bin": read_bin,
        ".tlog": read_tlog,
    }
    if source.is_dir():
        candidates = [
            p for p in source.iterdir() if p.is_file() and p.suffix.lower() in adapters
        ]
        if len({p.suffix.lower() for p in candidates}) != 1:
            raise ValueError("directory must contain exactly one supported recording format")
        parts = sorted(
            candidates,
            key=lambda p: (
                [int(s) if i % 2 else s for i, s in enumerate(re.split(r"([0-9]+)", p.name))],
                p.name,
            ),
        )
    else:
        parts = [source]
    for part in parts:
        if part.suffix.lower() not in adapters:
            raise ValueError("expected a supported recording or a bag directory")
        yield from adapters[part.suffix.lower()](part)
