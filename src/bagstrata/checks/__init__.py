"""One public module per detector. The module name is its CLI identifier."""

from __future__ import annotations

import pkgutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib import import_module

from ..model import Finding, Trace


@dataclass(frozen=True)
class Detector:
    summary: str
    run: Callable[[Trace], Iterable[Finding]]


def discover() -> dict[str, Detector]:
    """Only package-local public modules can be selected by CLI name."""
    result = {}
    for info in pkgutil.iter_modules(__path__):
        if info.ispkg or info.name.startswith("_"):
            continue
        module = import_module(f"{__name__}.{info.name}")
        summary = getattr(module, "SUMMARY", None)
        run = getattr(module, "run", None)
        if not isinstance(summary, str) or not summary.strip() or not callable(run):
            raise TypeError(f"{info.name} must define SUMMARY and run(trace)")
        result[info.name] = Detector(summary, run)
    return result
