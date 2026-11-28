"""A timeout stops the whole test run, not only the program the Core started.

Audit 2026-11-16 (df-evidence #9): Maven on Windows is `mvn.cmd`, which cmd.exe runs, and cmd.exe
starts java. `subprocess.run(timeout=...)` killed cmd.exe only; java kept the output pipes open, so
a 10 s timeout took 49.6 s and a test that hangs hung `deltafuse evidence` with it. The runner here
is a batch file (a shell script elsewhere) whose child sleeps far past the timeout. Since 3.4 П3
the Core starts the run from the templates (core/test_runs.py) with `workflow.tests.timeout`.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from deltafuse.core import test_runs


def _runner(root: Path) -> str:
    sleeper = f'"{sys.executable}" -c "import time; time.sleep(120)"'
    if os.name == "nt":
        (root / "slow.cmd").write_text(f"@echo off\r\n{sleeper}\r\n", encoding="utf-8")
        return "./slow.cmd"
    script = root / "slow.sh"
    script.write_text(f"#!/bin/sh\n{sleeper}\n", encoding="utf-8")
    script.chmod(0o755)
    return "./slow.sh"


def test_timeout_kills_the_runners_children_too(tmp_path: Path):
    runner = _runner(tmp_path)
    templates = test_runs.templates_of({"kind": "gradle", "suite": runner, "select": f"{runner} {{tests}}"})
    started = time.monotonic()
    run = test_runs.run(tmp_path, list(templates.suite), templates, timeout=3, label="suite")
    elapsed = time.monotonic() - started
    assert run.timed_out and run.exit_code == 124
    assert elapsed < 30, f"the run waited {elapsed:.1f}s for a 3s timeout"
