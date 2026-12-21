# Contributing to bagstrata

Pick an open issue and comment with the trace you plan to test. Check for an
existing assignee or linked PR. Fork the repository on GitHub, then run these
commands after substituting your fork owner and the issue number.

```bash
git clone https://github.com/hemalnakum011-lang/bagstrata.git
cd bagstrata
git remote add upstream https://github.com/hemalnakum011-lang/bagstrata.git
git fetch upstream
git switch -c issue-42-frame-check upstream/main
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest
```

## One independent detector

Add `src/bagstrata/checks/<slug>.py` and `tests/test_<slug>.py`. Use a lowercase
snake_case filename. Public modules are discovered automatically. No registration,
dependency, shared fixture, package initializer or CLI edits are needed.

- Declare `SUMMARY: str` and `run(trace: Trace) -> Iterator[Finding]`. Import
  `Trace` and `Finding` from `bagstrata.model` and `Iterator` from `collections.abc`.
  See [gaps](src/bagstrata/checks/gaps.py) for a working example.
- Each trace contains one nonempty topic in file order. `period_ns` may be absent.
  Header timestamps and selected values can be missing. Check availability explicitly.
  Use integer recorder nanoseconds for event bounds. Use the issue's units for detail.
- Yield `trace.issue(code, start, end, detail)` for each warning. State evidence,
  sample count or threshold. Avoid personal data and unproven causal claims.
  Use a unique code. The engine reserves `gap` for the overlap sweep.
- Keep state local and treat samples as read-only. No file or network access.
  Prefer a linear pass. Explain precision, boundary behavior and unusual complexity.
  Target 30–120 lines where helpful. Simpler correct implementations are welcome.
- Add focused tests using `Sample` and `analyze(rows, checks=["your_slug"])`.
  Assert codes, severity, topics, exact time bounds and useful detail. Include a
  clean trace, a failing trace, boundary equality and missing evidence. Use only
  small synthetic inputs. Keep tests independent of other detectors.

Use typed Python 3.9-compatible code, docstrings for public APIs, four spaces
and Ruff's 96-column format. Put annotation-only unions behind
`from __future__ import annotations`. Check your changes from the repository root.

```bash
slug=your_slug
ruff format "src/bagstrata/checks/$slug.py" "tests/test_$slug.py"
ruff check .
ruff format --check .
python -m pytest "tests/test_$slug.py" -q
python -m pytest
bagstrata checks
git add "src/bagstrata/checks/$slug.py" "tests/test_$slug.py"
git diff --cached --check
git diff --cached
git commit -m "Detect $slug in recorded traces"
git push -u origin HEAD
```

Open a PR from your branch to upstream main. Include `Closes #42` with the
actual issue number, one reproducible example and test output. Push review
fixes to the same branch.

## Before requesting review

- [ ] Only the intended module and test changed for a detector PR.
- [ ] The check stays silent without sufficient evidence and is repeatable.
- [ ] Documentation and tests agree on units, thresholds and endpoints.
- [ ] Full tests, lint and formatting pass. No real recordings or credentials.
