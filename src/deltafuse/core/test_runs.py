"""The test runs the Core builds and starts itself, from the human's templates (3.4 П3, section 3).

Until 3.4 the Worker wrote the test command and the Core read its spelling: pytest launchers, the
Maven/Gradle/pytest options that keep a suite whole, the runners it may use, the command rebuilt for
the isolated oracle. Now the human declares three templates in `workflow.tests` (a human setting,
read as committed) and the Core fills them:

```yaml
workflow:
  tests:
    kind: maven            # maven | gradle | pytest: which report to read and how {tests} expands
    suite: mvn -B test
    select: mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}
    report: [target/surefire-reports]   # optional; by default where the kind leaves its XML
    timeout: 900           # optional, seconds
    check: python {script} # docs/ops routes: the check file the Worker wrote, run by the Core
```

The Core adds only report options, from a closed list (owner's decision 6): pytest `--junitxml`,
`--tb=long`, `-p no:cacheprovider` (and no `PYTEST_ADDOPTS`/`PYTEST_PLUGINS`); Maven
`-DtrimStackTrace=false`. The test selection, profiles and modules are the template's.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from deltafuse.core import junit

KINDS = junit.KINDS
TEMPLATE_KEYS = ("kind", "suite", "select", "report", "timeout", "check")
PLACEHOLDER = "{tests}"
SCRIPT = "{script}"
# More selected tests than this and the selection is by class (JVM) or by file (pytest): `mvn.cmd`
# goes through cmd.exe, whose command line ends at 8 191 characters. The verdict is by id anyway.
MAX_SELECTED = 50
BASELINE_TIMEOUT = 1800
MIN_TIMEOUT = 120
TIMEOUT_FACTOR = 3
REPORT_OPTIONS = {
    "maven": ("-DtrimStackTrace=false",),
    "gradle": (),
    "pytest": ("--tb=long", "-p", "no:cacheprovider"),
}
_PYTEST_ENV_DROPPED = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")
REPORT_DIR = ".deltafuse/tmp"


class TestRunError(Exception):
    """The templates are missing or wrong: nothing was run."""


TestRunError.__test__ = False  # an exception, not a test class, for pytest collecting an importer


def split_command(text: str) -> tuple[str, ...]:
    """A template as arguments, the way a shell would pass them; a backslash is a path separator."""
    import shlex

    text = text.replace("\\", "/")
    try:
        return tuple(shlex.split(text))
    except ValueError:  # an unbalanced quote: the words as written
        return tuple(p for p in text.split(" ") if p)


@dataclass(frozen=True)
class Templates:
    kind: str | None
    suite: tuple[str, ...]
    select: tuple[str, ...]
    report: tuple[str, ...] = ()
    timeout: int | None = None
    check: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def runs_tests(self) -> bool:
        return bool(self.kind and self.suite and self.select)

    @property
    def digest(self) -> str:
        """The digest of `workflow.tests` as the human wrote it: a run is keyed on it too."""
        raw = json.dumps(self.raw, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        return "sha256:" + hashlib.sha256(raw).hexdigest()


def config_errors(raw: Any) -> list[str]:
    """What is wrong with a `workflow.tests` value (section 3.1); empty when it is valid."""
    if not isinstance(raw, dict):
        return ["config.yaml: workflow.tests must be a mapping (kind, suite, select; optional report, timeout, check)"]
    errors: list[str] = []
    unknown = sorted(set(raw) - set(TEMPLATE_KEYS))
    if unknown:
        errors.append(f"config.yaml: unknown workflow.tests keys {unknown}; known: {list(TEMPLATE_KEYS)}")
    runner = [key for key in ("kind", "suite", "select") if key in raw]
    if runner or "check" not in raw:
        kind = raw.get("kind")
        if kind not in KINDS:
            errors.append(f"config.yaml: workflow.tests.kind {kind!r} must be one of {list(KINDS)}")
        for key in ("suite", "select"):
            value = raw.get(key)
            if not isinstance(value, str) or not split_command(value):
                errors.append(f"config.yaml: workflow.tests.{key} must be a non-empty command")
        suite = raw.get("suite") if isinstance(raw.get("suite"), str) else ""
        select = raw.get("select") if isinstance(raw.get("select"), str) else ""
        if PLACEHOLDER in suite:
            errors.append("config.yaml: workflow.tests.suite runs the whole suite and takes no {tests}")
        if select and select.count(PLACEHOLDER) != 1:
            errors.append("config.yaml: workflow.tests.select must hold {tests} exactly once - the Core puts the "
                          "selected tests there")
        elif select and kind in ("gradle", "pytest") and PLACEHOLDER not in split_command(select):
            errors.append(f"config.yaml: workflow.tests.select: for kind {kind}, {{tests}} is an argument of its own "
                          "(the Core puts one or more arguments there)")
    report = raw.get("report")
    if report is not None and (not isinstance(report, list) or not all(
            isinstance(r, str) and r.strip() and ".." not in r.replace("\\", "/").split("/") for r in report)):
        errors.append("config.yaml: workflow.tests.report must be a list of directories relative to the product root")
    timeout = raw.get("timeout")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0):
        errors.append(f"config.yaml: workflow.tests.timeout {timeout!r} must be a positive number of seconds")
    check = raw.get("check")
    if check is not None and (not isinstance(check, str) or check.count(SCRIPT) != 1
                              or SCRIPT not in split_command(check)):
        errors.append("config.yaml: workflow.tests.check must be a command with {script} once, as an argument of "
                      "its own (the Core puts the check file there)")
    return errors


def templates_of(raw: Any) -> Templates | None:
    """The templates of a `workflow.tests` value; None when it is absent or invalid."""
    if raw is None or config_errors(raw):
        return None
    return Templates(
        kind=raw.get("kind"),
        suite=split_command(raw["suite"]) if isinstance(raw.get("suite"), str) else (),
        select=split_command(raw["select"]) if isinstance(raw.get("select"), str) else (),
        report=tuple(str(r).replace("\\", "/").strip("/") for r in raw.get("report") or ()),
        timeout=raw.get("timeout"),
        check=split_command(raw["check"]) if isinstance(raw.get("check"), str) else (),
        raw=dict(raw),
    )


def load(product_root: Path | str) -> Templates | None:
    """`workflow.tests` of the product, through the one config reader (as committed inside
    `human_settings_as_committed`)."""
    from deltafuse.core.config import config_section

    return templates_of(config_section(product_root, "workflow").get("tests"))


def configured(product_root: Path | str) -> bool:
    """The product declares `workflow.tests` (valid or not)."""
    from deltafuse.core.config import config_section

    return config_section(product_root, "workflow").get("tests") is not None


def missing_message(route: str = "code") -> str:
    if route in ("docs", "ops"):
        return ("the product declares no check template: the human adds `workflow.tests.check` (for example "
                "`python {script}`) to .deltafuse/config.yaml, a human setting the Worker does not edit")
    return ("the product declares no test templates: the human adds `workflow.tests` (kind, suite, select) to "
            ".deltafuse/config.yaml, a human setting the Worker does not edit - for example `kind: maven`, "
            "`suite: mvn -B test`, `select: mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}`")


# --- {tests} ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """One selected test, or a whole class / file: `where` is the JVM class (no module, no nested
    part) or the pytest file; `name` the method or the node path in the file, None for all of it."""

    where: str
    name: str | None = None


def jvm_target(test_id: str) -> Target:
    """`[module/]pkg.Class[$Inner]::method` -> the target the Core selects. A nested class is selected
    by its top-level class whole (the verdict is by id); the module prefix is not part of `-Dtest`."""
    cls, sep, method = test_id.partition("::")
    cls = cls.rpartition("/")[2]
    if "$" in cls:
        return Target(cls.split("$", 1)[0])
    method = junit.method_id(f"x::{method}").split("::", 1)[1] if sep else ""
    return Target(cls, method or None)


def _grouped(targets: Iterable[Target], *, by_where: bool) -> dict[str, list[str] | None]:
    out: dict[str, list[str] | None] = {}
    for target in targets:
        if by_where or target.name is None:
            out[target.where] = None
            continue
        if target.where in out and out[target.where] is None:
            continue
        out.setdefault(target.where, [])
        names = out[target.where]
        assert names is not None
        if target.name not in names:
            names.append(target.name)
    return out


def tests_arguments(kind: str, targets: list[Target]) -> list[str]:
    """What `{tests}` becomes (section 3.2): one argument for Maven, `--tests X` pairs for Gradle,
    node ids for pytest."""
    if not targets:
        raise TestRunError("no test is selected: there is nothing to put in {tests}")
    grouped = _grouped(targets, by_where=len(targets) > MAX_SELECTED)
    if kind == "maven":
        parts = [where if names is None else f"{where}#{'+'.join(names)}" for where, names in grouped.items()]
        return [",".join(parts)]
    if kind == "gradle":
        out: list[str] = []
        for where, names in grouped.items():
            for name in [None] if names is None else names:
                out += ["--tests", where if name is None else f"{where}.{name}"]
        return out
    if kind == "pytest":
        out = []
        for where, names in grouped.items():
            out += [where] if names is None else [f"{where}::{name}" for name in names]
        return out
    raise TestRunError(f"unknown kind {kind!r}")


tests_arguments.__test__ = False  # a helper, not a test, for pytest collecting a module importing it


def fill(template: tuple[str, ...], kind: str, targets: list[Target]) -> list[str]:
    """The `select` template with `{tests}` filled."""
    args = tests_arguments(kind, targets)
    out: list[str] = []
    for arg in template:
        if arg == PLACEHOLDER:
            out += args
        elif PLACEHOLDER in arg:
            out.append(arg.replace(PLACEHOLDER, ",".join(args) if kind == "maven" else " ".join(args)))
        else:
            out.append(arg)
    return out


def report_options(kind: str, report_file: str | None) -> list[str]:
    """The closed list of options the Core adds to a template (owner's decision 6)."""
    extra = list(REPORT_OPTIONS[kind])
    if kind == "pytest":
        extra = [f"--junitxml={report_file}", *extra]
    return extra


# --- running ------------------------------------------------------------------------------------


@dataclass
class Run:
    """One run the Core made, and what its report says."""

    command: list[str]
    exit_code: int
    timed_out: bool
    duration_s: float
    log: str
    cases: dict[str, junit.Case]
    report_files: list[str]
    timeout: int

    @property
    def reported(self) -> bool:
        return bool(self.report_files)

    def ids(self, *reds: str) -> list[str]:
        return sorted(tid for tid, case in self.cases.items() if case.red in reds)


def report_dirs(product_root: Path, templates: Templates) -> list[Path]:
    """Where the kind leaves its XML: the configured directories, else every Surefire, Failsafe or
    Gradle results directory of the product (the walk of test_reports.jvm_report_files)."""
    root = Path(product_root)
    if templates.report:
        return [root / rel for rel in templates.report]
    from deltafuse.core.test_reports import jvm_report_files

    return sorted({p.parent for p in jvm_report_files(root)})


def _report_files(product_root: Path, templates: Templates) -> list[Path]:
    if templates.report:
        found: list[Path] = []
        for folder in report_dirs(product_root, templates):
            found += folder.rglob("TEST-*.xml") if folder.is_dir() else []
        return sorted(found)
    from deltafuse.core.test_reports import jvm_report_files

    return jvm_report_files(Path(product_root))


def clear_reports(product_root: Path, templates: Templates) -> None:
    """Delete the `TEST-*.xml` an earlier build left (build output, outside every manifest)."""
    for path in _report_files(product_root, templates):
        try:
            path.unlink()
        except OSError:
            pass


def run(product_root: Path | str, argv: list[str], templates: Templates, *, timeout: int, label: str) -> Run:
    """Start *argv* (a filled template) at the product root with the report options, wait at most
    *timeout* seconds (the whole process tree is killed after), read the report."""
    from deltafuse.core.evidence import EvidenceRunError, _launch, decode_output, resolve_runner

    root = Path(product_root)
    kind = templates.kind or "pytest"
    report_file = None
    if kind == "pytest":
        (root / REPORT_DIR).mkdir(parents=True, exist_ok=True)
        report_file = f"{REPORT_DIR}/junit-{label}.xml"
        (root / report_file).unlink(missing_ok=True)
    else:
        clear_reports(root, templates)
    command = [*argv, *report_options(kind, report_file)]
    env = None
    if kind == "pytest":
        env = {k: v for k, v in os.environ.items() if k not in _PYTEST_ENV_DROPPED}
    started = time.time()
    try:
        launch = resolve_runner(command, root)
    except EvidenceRunError as ex:
        raise TestRunError(str(ex)) from ex
    try:
        code, out, err, timed_out = _launch(launch, cwd=root, timeout=timeout, env=env)
        log = (decode_output(out) + decode_output(err)).strip()
    except FileNotFoundError as ex:
        code, timed_out, log = 127, False, f"runner `{command[0]}` not found on PATH ({ex})"
    duration = round(time.time() - started, 1)
    if kind == "pytest":
        path = root / str(report_file)
        files = [path] if path.is_file() and path.stat().st_mtime >= started - 1 else []
    else:
        files = []
        for path in _report_files(root, templates):
            try:
                if path.stat().st_mtime >= started - 1:
                    files.append(path)
            except OSError:
                continue
    cases = junit.read_files(files, kind=kind, root=root) if files else {}
    return Run(
        command=command, exit_code=code, timed_out=timed_out, duration_s=duration, log=log, cases=cases,
        report_files=[p.relative_to(root).as_posix() for p in files], timeout=timeout,
    )


def run_check(product_root: Path | str, script: str, templates: Templates, *, timeout: int) -> Run:
    """The docs/ops check file *script* run by `workflow.tests.check` (owner's decision 7): its exit
    code is the verdict; it reports no test."""
    from deltafuse.core.evidence import EvidenceRunError, _launch, decode_output, resolve_runner

    root = Path(product_root)
    command = [script if arg == SCRIPT else arg for arg in templates.check]
    started = time.time()
    try:
        code, out, err, timed_out = _launch(resolve_runner(command, root), cwd=root, timeout=timeout)
        log = (decode_output(out) + decode_output(err)).strip()
    except EvidenceRunError as ex:
        raise TestRunError(str(ex)) from ex
    except FileNotFoundError as ex:
        code, timed_out, log = 127, False, f"runner `{command[0]}` not found on PATH ({ex})"
    return Run(command=command, exit_code=code, timed_out=timed_out, duration_s=round(time.time() - started, 1),
               log=log, cases={}, report_files=[], timeout=timeout)


__all__ = [
    "KINDS", "Templates", "Target", "Run", "TestRunError", "config_errors", "templates_of", "load", "configured",
    "jvm_target", "tests_arguments", "fill", "report_options", "report_dirs", "clear_reports", "run", "run_check",
    "split_command", "missing_message",
]
