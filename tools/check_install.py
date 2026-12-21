"""Exercise each distribution in a clean environment outside the source tree."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def check(artifact: Path, extras: bool) -> None:
    env = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PIP_TARGET", "PIP_PREFIX"):
        env.pop(name, None)
    env.update(PYTHONNOUSERSITE="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    with tempfile.TemporaryDirectory(prefix="bagstrata-check-") as folder:
        root = Path(folder).resolve()
        if root.is_relative_to(Path(__file__).resolve().parents[1]):
            raise RuntimeError("set TMPDIR outside the checkout")
        venv = root / "env"
        bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        cli = bin_dir / ("bagstrata.exe" if os.name == "nt" else "bagstrata")

        def run(*args: str | Path, code: int = 0) -> str:
            result = subprocess.run(args, cwd=root, env=env, text=True, capture_output=True)
            if result.returncode != code:
                raise RuntimeError(f"{args[0]} returned {result.returncode}: {result.stderr}")
            return result.stdout

        run(sys.executable, "-I", "-m", "venv", venv)
        package = str(artifact.resolve()) + ("[compression,flight]" if extras else "")
        run(python, "-I", "-m", "pip", "install", "--no-cache-dir", package)
        run(python, "-I", "-m", "pip", "check")
        probe = """
import bagstrata, importlib.metadata, pathlib, sys
path = pathlib.Path(bagstrata.__file__).resolve()
assert path.is_relative_to(pathlib.Path(sys.prefix).resolve()), path
assert 'site-packages' in path.parts, path
assert importlib.metadata.version('bagstrata') == sys.argv[1]
print(path)
"""
        version = run(cli, "--version").strip()
        assert version == artifact.name.split("-")[1].removesuffix(".tar.gz")
        installed = run(python, "-I", "-c", probe, version).strip()
        if extras:
            run(
                python,
                "-I",
                "-c",
                "import lz4.frame, zstandard, pymavlink.dialects.v20.ardupilotmega",
            )
        assert run(python, "-I", "-m", "bagstrata", "checks") == run(cli, "checks")
        profile = root / "profile.json"
        profile.write_text(run(cli, "demo", "clean.db3", "--clean"), encoding="utf-8")
        args = ("--profile", profile, "--check", "age", "--check", "gaps", "--check", "clocks")
        assert "0 findings" in run(
            cli, "analyze", "clean.db3", *args, "--html", "report.html", "--fail-on", "warning"
        )
        assert "/*REPORT_DATA*/" not in (root / "report.html").read_text(encoding="utf-8")
        run(cli, "demo", "fault.db3")
        result = json.loads(
            run(cli, "analyze", "fault.db3", *args, "--json", "--memory-mb", "4", code=1)
        )
        assert len(result["findings"]) == 8
        assert (
            json.loads(run(cli, "compare", "clean.db3", "fault.db3", *args))["delta"]["/imu"][
                "max_gap_ms"
            ]
            == 600
        )
        print(f"{artifact.name} extras={extras} CLI={cli} import={installed} OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path, nargs="+")
    parser.add_argument("--extras", action="store_true")
    options = parser.parse_args()
    for file in options.artifacts:
        check(file, options.extras)
