"""The evidence summary reads the test run's output in the encoding the run wrote it in.

Audit 2026-11-16 (df-evidence #14): on a Russian Windows a child process writes its pipe in the
ANSI code page (cp1251), and the Core decoded it as UTF-8 with `replace` - the summary of every
record with a Cyrillic message was mojibake. Since 3.4 П3 every run is the Core's own
(core/test_runs.py); its log is what a record's summary is cut from.
"""

from __future__ import annotations

import codecs
import locale
import sys
from pathlib import Path

import pytest

from deltafuse.core import test_runs

MESSAGE = "Ожидалось 3, получено 0"


def _run(tmp_path: Path, encoding: str) -> str:
    (tmp_path / "say.py").write_text(
        "import sys\n"
        f"sys.stdout.buffer.write({MESSAGE!r}.encode({encoding!r}))\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    templates = test_runs.templates_of({"check": f"{Path(sys.executable).as_posix()} {{script}}"})
    return test_runs.run_check(tmp_path, "say.py", templates, timeout=60).log


def test_summary_decodes_the_locale_encoding(tmp_path: Path):
    encoding = locale.getpreferredencoding(False)
    if codecs.lookup(encoding).name == "utf-8":
        pytest.skip("the locale encoding is UTF-8 here, so there is nothing else to decode")
    try:
        MESSAGE.encode(encoding)
    except UnicodeEncodeError:
        pytest.skip(f"{encoding} cannot write the message")
    assert MESSAGE in _run(tmp_path, encoding)


def test_summary_keeps_utf8_output(tmp_path: Path):
    assert MESSAGE in _run(tmp_path, "utf-8")
