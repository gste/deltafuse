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


_GRADLE_BUILD_FILES = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")


def default_templates(product_root: Path | str) -> dict[str, Any]:
    """The templates `init` writes for a new product, by the build it has: `pom.xml` - Maven (with
    `failIfNoSpecifiedTests=false`, which a multi-module build needs), a Gradle build - Gradle, else
    pytest. The human edits them; they are a human setting."""
    root = Path(product_root)
    check = "python {script}"
    if (root / "pom.xml").is_file():
        return {"kind": "maven", "suite": "mvn -B test",
                "select": "mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}", "check": check}
    if any((root / name).is_file() for name in _GRADLE_BUILD_FILES):
        gradle = "./gradlew" if (root / "gradlew").is_file() else "gradle"
        return {"kind": "gradle", "suite": f"{gradle} test --rerun", "select": f"{gradle} test --rerun {{tests}}",
                "check": check}
    return {"kind": "pytest", "suite": "python -m pytest", "select": "python -m pytest {tests}", "check": check}


def default_templates_yaml(product_root: Path | str, indent: str = "  ") -> str:
    """`default_templates` as the `tests:` block of the config's `workflow:` section."""
    lines = [f"{indent}tests:"]
    for key, value in default_templates(product_root).items():
        lines.append(f"{indent}  {key}: {value}" if key == "kind" else f"{indent}  {key}: \"{value}\"")
    return "\n".join(lines) + "\n"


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


# --- what a task's run selects -----------------------------------------------------------------


def gate_code(change_dir: Path | str, gate: str = "decomposed") -> dict[str, str] | None:
    """The code manifest recorded by *gate* in the Change's journal; None when the gate is not held
    or its manifest does not rebuild."""
    from deltafuse.core import gates, manifest

    row = gates.fold(change_dir).held.get(gate)
    digest = ((row or {}).get("tree") or {}).get("code")
    if not isinstance(digest, str):
        return None
    return manifest.load(change_dir, digest)


def tree_code(change_dir: Path | str, record: dict[str, Any] | None) -> dict[str, str] | None:
    """The code manifest an evidence record carries (its `tree.code`)."""
    from deltafuse.core import manifest

    digest = (((record or {}).get("tree") or {}).get("code"))
    return manifest.load(change_dir, digest) if isinstance(digest, str) else None


def changed_since(before: dict[str, str], after: dict[str, str]) -> list[str]:
    from deltafuse.core import manifest

    return sorted(manifest.diff(before, after))


def code_now(product_root: Path | str, change_dir: Path | str | None = None) -> dict[str, str]:
    """The code manifest of the disk now; a Change's own (*change_dir*) holds its write set's files outside
    the code roots too (3.4 П2, `pom.xml`), as its records' `tree.code` does."""
    from deltafuse.core import manifest

    return manifest.compute(product_root, change_dir, ("code",))["code"]


def declared_test_files(product_root: Path | str, change_dir: Path | str) -> list[str] | None:
    """The test files written or changed since the `decomposed` gate (section 4, step 1; owner's
    decision 9): the test side (`is_test_source`) of the difference of that gate's code manifest and
    the disk now - not git, so a commit in the middle of a Change changes nothing. None when the gate
    is not recorded.

    3.4 П2 seam: П2 computes a step's `changed_paths` from the manifests too; this is П3's own use of
    the same difference (the task's tests), not the phase judgement."""
    from deltafuse.core.product_layout import product_layout

    before = gate_code(change_dir)
    if before is None:
        return None
    now = code_now(product_root, change_dir)
    layout = product_layout(product_root)
    return [rel for rel in changed_since(before, now) if rel in now and layout.is_test_source(rel)]


def file_targets(product_root: Path | str, kind: str, files: list[str]) -> list[Target]:
    """`{tests}` for whole test files: their classes (JVM) or the files themselves (pytest)."""
    if kind == "pytest":
        return [Target(rel) for rel in files if rel.endswith(".py")]
    from deltafuse.core.test_reports import jvm_source_classes

    out: list[Target] = []
    for rel in files:
        if not rel.endswith(junit.JVM_SOURCE_SUFFIXES):
            continue
        package, names = jvm_source_classes(Path(product_root) / rel)
        stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        for name in sorted(names, key=lambda n: (n != stem, n)):
            target = Target(f"{package}.{name}" if package else name)
            if target not in out:
                out.append(target)
    return out


def id_targets(kind: str, ids: list[str], frozen: dict[str, Any] | None = None) -> list[Target]:
    """`{tests}` for test ids: JVM ids directly, pytest ids through the file the Red froze them in
    (`red_oracle_tests.tests[].path`)."""
    if kind != "pytest":
        return [jvm_target(tid) for tid in ids]
    from deltafuse.core.oracle import _resolve

    entries = [(str(e.get("path")), str(e.get("test"))) for e in (frozen or {}).get("tests") or []]
    modules = sorted({path for path, _ in entries})
    out: list[Target] = []
    for tid in ids:
        for rel, path, _unique in _resolve(tid, modules):
            target = Target(rel, "::".join(path))
            if target not in out:
                out.append(target)
    return out


def in_files(test_id: str, files: list[str], kind: str, product_root: Path | str) -> bool:
    from deltafuse.core.test_reports import test_in_files

    return test_in_files(test_id, files, "pytest" if kind == "pytest" else "jvm", Path(product_root))


def timeout_for(change_dir: Path | str | None, templates: Templates, *, baseline: bool = False) -> int:
    """Section 9: `workflow.tests.timeout`; else 1 800 s for the baseline and, after it,
    `max(120, 3 x the baseline's duration)` - the same on any machine the Change goes on."""
    if templates.timeout:
        return int(templates.timeout)
    if baseline or change_dir is None:
        return BASELINE_TIMEOUT
    base = baseline_record(change_dir)
    duration = (base or {}).get("duration_s")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        return max(MIN_TIMEOUT, int(TIMEOUT_FACTOR * float(duration) + 0.999))
    return BASELINE_TIMEOUT


def baseline_record(change_dir: Path | str) -> dict[str, Any] | None:
    """The Change's baseline suite record (role `baseline`), when there is one."""
    import yaml

    folder = Path(change_dir) / "evidence" / "suite"
    for path in sorted(folder.glob("*.yaml")) if folder.is_dir() else []:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict) and data.get("role") == "baseline":
            return data
    return None


def timeout_message(timeout: int, templates: Templates, change_dir: Path | str | None) -> str:
    """A run that timed out names the key and the baseline's duration (A-14)."""
    base = baseline_record(change_dir) if change_dir is not None else None
    said = (f"; the baseline suite run of this Change took {base.get('duration_s')} s" if base else "")
    how = "workflow.tests.timeout" if templates.timeout else (
        f"no workflow.tests.timeout is set, so the Core allowed {timeout} s"
        + (" (3 x the baseline, at least 120 s)" if base else ""))
    return (f"the test run timed out after {timeout} s ({how}{said}); the human raises `workflow.tests.timeout` in "
            ".deltafuse/config.yaml if the product's build needs longer")


def _target_text(kind: str, target: Target) -> str:
    if target.name is None:
        return target.where
    return f"{target.where}::{target.name}" if kind == "pytest" else f"{target.where}#{target.name}"


def select_description(product_root: Path | str, change_dir: Path | str, templates: Templates, phase: str,
                       task: str) -> dict[str, Any] | None:
    """What `deltafuse evidence --phase red|green --task <task>` will start, as `next --json` shows it
    (`run`, B-11): the filled `select` with the report options, the tests it selects, the timeout. None
    when nothing would be selected yet (no test written since `decomposed`, no Red to answer)."""
    import yaml

    from deltafuse.core.context import path_is_listed
    from deltafuse.core.evidence import _task_allowed_paths

    root, change_dir = Path(product_root), Path(change_dir)
    kind = str(templates.kind)
    if phase == "red":
        files = declared_test_files(root, change_dir) or []
        allowed = _task_allowed_paths(change_dir, task)
        files = [rel for rel in files if path_is_listed(rel, allowed)] or files
        targets = file_targets(root, kind, files)
    else:
        try:
            red = yaml.safe_load((change_dir / "evidence" / "red" / f"{task}.yaml").read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return None
        ids = [str(t) for t in ((red.get("tests") or {}).get("failed") or [])]
        targets = id_targets(kind, ids, red.get("red_oracle_tests")) if ids else []
    if not targets:
        return None
    label = f"{phase}-{task}"
    command = [*fill(templates.select, kind, targets),
               *report_options(kind, f"{REPORT_DIR}/junit-{label}.xml" if kind == "pytest" else None)]
    return {"template": "select", "command": command, "tests": [_target_text(kind, t) for t in targets],
            "timeout": timeout_for(change_dir, templates)}


# --- the whole suite: one run per manifest (section 6) ----------------------------------------------

SUITE_DIR = "suite"


def suite_key(code_digest: str) -> str:
    return str(code_digest)[:16]


def suite_path(change_dir: Path | str, code_digest: str) -> Path:
    return Path(change_dir) / "evidence" / SUITE_DIR / f"{suite_key(code_digest)}.yaml"


def current_code_digest(product_root: Path | str, change_dir: Path | str | None = None, *,
                        write_set: dict[str, Any] | None = None) -> str:
    """The suite's key now: the Change's code manifest, as `run_suite` records it in `tree.code` (with
    the write set's files outside the code roots, 3.4 П2: the standing set, or *write_set* - the one the
    `decomposed` gate is about to record) - one definition for the record and its reader."""
    from deltafuse.core import manifest

    if write_set is None:
        return manifest.section_digests(product_root, ("code",), change_dir)["code"]
    return manifest.digest(manifest.compute(product_root, change_dir, ("code",), write_set=write_set)["code"])


def suite_record(change_dir: Path | str, product_root: Path | str, templates: Templates,
                 code_digest: str | None = None) -> dict[str, Any] | None:
    """The suite record of the code manifest *code_digest* (by default the disk's now), built from these
    templates; None when there is none - or it was built from other templates (a human's edit of
    `workflow.tests` is a new run) or for another manifest."""
    import yaml

    digest = code_digest or current_code_digest(product_root, change_dir)
    path = suite_path(change_dir, digest)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict) or data.get("tests_digest") != templates.digest:
        return None
    if ((data.get("tree") or {}).get("code")) != digest:
        return None
    return data


def suite_records(change_dir: Path | str) -> list[Path]:
    folder = Path(change_dir) / "evidence" / SUITE_DIR
    return sorted(folder.glob("*.yaml")) if folder.is_dir() else []


def lagging_reds(change_dir: Path | str, product_root: Path | str) -> set[str]:
    """The frozen Red tests of one Change's live `changes` tasks that have no authentic Green yet."""
    import yaml

    from deltafuse.core.fsm import green_record_errors
    from deltafuse.core.gates import closed_tasks

    change_dir = Path(change_dir)
    closed = closed_tasks(change_dir)
    out: set[str] = set()
    for red_file in sorted((change_dir / "evidence" / "red").glob("*.yaml")):
        task = red_file.stem
        if task in closed:
            continue
        try:
            red = yaml.safe_load(red_file.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if red.get("result") != "expected-failure":
            continue
        failed = [str(t) for t in ((red.get("tests") or {}).get("failed") or [])]
        green_file = change_dir / "evidence" / "green" / f"{task}.yaml"
        if green_file.is_file() and not green_record_errors(red_file, green_file, Path(product_root), route="code",
                                                            label=f"green of {task}"):
            continue
        out.update(failed)
    return out


def expected_failures(change_dir: Path | str, product_root: Path | str, *, own: bool = True) -> set[str]:
    """Section 6: the frozen Red tests of live `changes` tasks that have no authentic Green yet. A task's
    Red test failing in the suite before its Green is expected, not a regression - also another live
    Change's (3.4 П2+П3: two Changes share the tree, each judged by its own write set; "чужой Red
    ожидаем"). *own*=False leaves this Change's own out (the baseline, before its Declare)."""
    from deltafuse.core.receipts import change_dirs

    change_dir = Path(change_dir)
    out = lagging_reds(change_dir, product_root) if own else set()
    here = change_dir.resolve()
    for _, other in change_dirs(product_root, archived=False):
        if Path(other).resolve() != here:
            out |= lagging_reds(other, product_root)
    return out


def _suite_tests(kind: str, cases: dict[str, junit.Case]) -> dict[str, Any]:
    def ids(*words: str) -> list[str]:
        return sorted(tid for tid, case in cases.items() if case.red in words)

    return {
        "source": kind,
        "passed": ids("passed"),
        "failed": ids("assertion", "product", "test-code", "outside"),
        "not_run": ids("not-run", "absent"),
        "skipped": ids("skipped"),
        # every test that did not pass, with what threw and where; a passing one is its id above
        "cases": [cases[tid].as_record() for tid in sorted(cases) if cases[tid].red not in ("passed", "skipped")],
    }


def run_suite(change_dir: Path | str, product_root: Path | str, templates: Templates, *, role: str,
              held: bool = False, write_set: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run `suite` on the code as it is now and write `evidence/suite/<16 hex of tree.code>.yaml` (it
    replaces a record of the same manifest, and a baseline stays the baseline: 3.4 П4). *held*: the caller
    (`done`) holds the product lock. *write_set*: the set the `decomposed` gate is about to record, so the
    baseline's key is the gate's manifest (3.4 П4: no second run on the same tree after the gate)."""
    import yaml

    from deltafuse.core import manifest
    from deltafuse.core.evidence import _load_change_id, _sanitize_command, write_stamped_evidence

    change_dir, root = Path(change_dir), Path(product_root)
    if role != "baseline":
        try:
            prior = yaml.safe_load(suite_path(change_dir, current_code_digest(root, change_dir, write_set=write_set))
                                   .read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            prior = None
        if isinstance(prior, dict) and prior.get("role") == "baseline":
            role = "baseline"  # a run again on the baseline's own tree (`--phase suite`) keeps the "before"
    timeout = timeout_for(change_dir, templates, baseline=role == "baseline")
    got = run(root, list(templates.suite), templates, timeout=timeout, label="suite")
    expected = expected_failures(change_dir, root, own=role != "baseline")
    if role == "baseline":
        # 3.4 П6: a bugfix opened for a red check starts on that red tree - its baseline expects the tests the check
        # found failing; every later run asks them to pass.
        from deltafuse.core.check import cited_failures

        expected |= cited_failures(change_dir)
    not_ok = [tid for tid, case in got.cases.items() if case.red not in ("passed", "skipped")]
    refused: list[str] = []
    if got.timed_out:
        refused.append(timeout_message(timeout, templates, change_dir))
    elif not got.reported:
        refused.append(f"the suite left no JUnit report; it exited {got.exit_code}: {got.log[-300:] or 'no output'}")
    # A suite of no test is a product without tests yet: nothing unexpected. That the Change's own tests
    # ran and passed is `implemented.suite`'s check of the frozen tests (`frozen_test_errors`).
    unexpected = sorted(t for t in not_ok if t not in expected)
    tree = manifest.record_tree(root, change_dir, sections=manifest.EVIDENCE_SECTIONS, write_set=write_set)
    suite_tests = _suite_tests(str(templates.kind), got.cases)
    payload: dict[str, Any] = {
        "schema_version": 4,
        "change": _load_change_id(change_dir),
        "task": None,
        "phase": "suite",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "role": role,
        "tests_digest": templates.digest,
        "command": _sanitize_command(list(got.command)),
        "exit_code": got.exit_code,
        "duration_s": got.duration_s,
        "timeout": timeout,
        "result": "blocked" if refused else ("passed" if not not_ok else "failed"),
        "expected": sorted(t for t in not_ok if t in expected),
        "unexpected": unexpected,
        "tests": suite_tests,
        "summary": got.log[-800:] if got.log else "no output",
        "spec_status": "unchanged",
        "tree": tree,
        "base_revision": manifest.base_revision_of(tree),
    }
    if refused:
        payload["refused"] = refused
    if role == "baseline":
        # 3.4 П5 (section 2.10, A-3): a test there before the Change is behaviour already accepted - frozen as Red
        # freezes its oracle (core/oracle.py): Python per test, JVM per file.
        frozen = freeze_base_tests(root, change_dir, suite_tests.get("passed") or [], write_set=write_set)
        if frozen is not None:
            payload["frozen"] = frozen
    dest = suite_path(change_dir, tree["code"])
    return write_stamped_evidence(dest, payload, root, held=held)


def suite_failures(record: dict[str, Any]) -> list[str]:
    """What keeps a suite record from being green: its refusal, then its unexpected failures."""
    out = [str(e) for e in record.get("refused") or []]
    unexpected = [str(t) for t in record.get("unexpected") or []]
    if unexpected:
        cases = {c.get("id"): c for c in (record.get("tests") or {}).get("cases") or [] if isinstance(c, dict)}
        shown = []
        for tid in unexpected[:8]:
            case = cases.get(tid) or {}
            detail = ", ".join(str(case[k]) for k in ("red", "type", "frame") if case.get(k))
            shown.append(f"{tid} ({detail})" if detail else tid)
        out.append(f"{len(unexpected)} test(s) did not pass: " + "; ".join(shown)
                   + (" ..." if len(unexpected) > 8 else ""))
    return out


def run_description(product_root: Path | str, change_dir: Path | str | None, templates: Templates, *,
                    baseline: bool = False) -> dict[str, Any]:
    """What `done` will start for a suite requirement, as `next --json` shows it (`run`, B-11)."""
    return {"template": "suite", "command": [*templates.suite, *report_options(str(templates.kind),
                                                                                f"{REPORT_DIR}/junit-suite.xml")],
            "tests": [], "timeout": timeout_for(change_dir, templates, baseline=baseline)}


def red_test_files(change_dir: Path | str) -> set[str]:
    """The test files the Red records of this Change's tasks froze (`test_files`)."""
    import yaml

    out: set[str] = set()
    for red_file in sorted((Path(change_dir) / "evidence" / "red").glob("*.yaml")):
        try:
            red = yaml.safe_load(red_file.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        out.update(str(p) for p in red.get("test_files") or [])
    return out


def freeze_base_tests(product_root: Path | str, change_dir: Path | str, passed: list[str], *,
                      write_set: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The oracle of every test there before the Change (3.4 П5, section 2.10): the test files of the code manifest
    the baseline runs on, frozen as Red freezes its oracle (`oracle.freeze_red_oracle`) - a Python test by its
    body and what it relies on, a JVM file whole. None when the product has no test file."""
    from deltafuse.core import manifest
    from deltafuse.core.oracle import freeze_red_oracle
    from deltafuse.core.product_layout import product_layout

    layout = product_layout(product_root)
    code = manifest.compute(product_root, change_dir, ("code",), write_set=write_set)["code"]
    files = sorted(rel for rel in code if layout.is_test(rel))
    if not files:
        return None
    return freeze_red_oracle(product_root, files, [str(t) for t in passed], test_files=files)


def named_test_files(change_dir: Path | str, product_root: Path | str | None = None) -> set[str]:
    """The test files a live task names literally in its allowed_paths (3.4 П5, section 2.10): the tests of the
    base the Change may change - the write set's `existing_tests` and the `plan` gate show them to the human."""
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.product_layout import product_layout
    from deltafuse.core.writeset import live_task_meta

    root = Path(product_root) if product_root is not None else find_repo_root(Path(change_dir))
    layout = product_layout(root)
    out: set[str] = set()
    for meta in live_task_meta(change_dir).values():
        for raw in meta.get("allowed_paths") or []:
            if isinstance(raw, str) and not any(ch in raw for ch in "*?[") and layout.is_test(raw.strip("/")):
                out.add(raw.strip("/"))
    return out


def kept_tests_errors(change_dir: Path | str, product_root: Path | str | None = None) -> list[str]:
    """The one definition of "the tests the Change found are in place" (3.4 П4 section 2.4, П5 section 2.10, A-3),
    for every task: each test frozen by the baseline run of the `decomposed` gate (`frozen`) is there with the
    oracle it had - its body and what it relies on; a JVM file whole - except in a file a live task names
    literally in its allowed_paths (the human saw it in the plan). A new test beside them changes none. Without
    a baseline run (no test templates): each test file of the `decomposed` gate's manifest keeps its content."""
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.oracle import red_oracle_changes
    from deltafuse.core.product_layout import product_layout

    change_dir = Path(change_dir)
    root = Path(product_root) if product_root is not None else find_repo_root(change_dir)
    named = named_test_files(change_dir, root)
    frozen = (baseline_record(change_dir) or {}).get("frozen")
    if isinstance(frozen, dict):
        kept = {**frozen,
                "tests": [t for t in frozen.get("tests") or [] if str(t.get("path")) not in named],
                "files": [f for f in frozen.get("files") or [] if str(f.get("path")) not in named]}
        changes = red_oracle_changes(root, kept)
        if not changes:
            return []
        return ["a test there before the Change no longer has the oracle the baseline froze: " + "; ".join(changes[:8])
                + (f" and {len(changes) - 8} more" if len(changes) > 8 else "")
                + ". Restore it - the behaviour it pins is accepted; a task that must change it names its file in "
                "allowed_paths, and the human sees it in the plan"]
    before = gate_code(change_dir)
    if before is None:
        return []  # no manifest of the `decomposed` gate: no test the Change found is known (`preserves` says so)
    after = code_now(root, change_dir)
    layout = product_layout(root)
    declared = red_test_files(change_dir) | named
    touched = [rel for rel, sha in sorted(before.items())
               if layout.is_test(rel) and rel not in declared and after.get(rel) != sha]
    if not touched:
        return []
    return ["the tests the Change found stay as they were; changed or deleted since the `decomposed` gate: "
            + ", ".join(f"{rel} ({'deleted' if rel not in after else 'changed'})" for rel in touched[:8])
            + (f" and {len(touched) - 8} more" if len(touched) > 8 else "")]


def base_tests_errors(change_dir: Path | str, product_root: Path | str, record: dict[str, Any],
                      kind: str) -> list[str]:
    """Every test that passed in the baseline run is in this suite run's report and passed (3.4 П5, section 2.10),
    but one in a file a live task names literally: a deleted test does not pass by being absent."""
    base = baseline_record(change_dir)
    if base is None or base is record or base.get("tree") == record.get("tree"):
        return []
    named = sorted(named_test_files(change_dir, product_root))
    passed = {str(t) for t in ((record.get("tests") or {}).get("passed") or [])}
    before = [str(t) for t in ((base.get("tests") or {}).get("passed") or [])]
    gone = [t for t in before if t not in passed and not (named and in_files(t, named, kind, product_root))]
    if not gone:
        return []
    return [f"the suite run did not pass {len(gone)} test(s) that passed before the Change: {gone[:5]} - a test of "
            "the base stays and passes"]


def preserves_errors(change_dir: Path | str, task: str, product_root: Path | str | None = None) -> list[str]:
    """A task that keeps the behaviour (`requirement_delta: preserves`, 3.4 П4 section 2.4): the product under its
    allowed_paths changed since the `decomposed` gate's manifest - the "before", whose suite
    `decomposed.baseline` ran green. The "after" - the whole suite green on the current tree, and the tests the
    Change found in place (`kept_tests_errors`, 3.4 П5: for every task) - is `implemented.suite`."""
    from deltafuse.core.context import path_is_listed
    from deltafuse.core.evidence import _task_allowed_paths
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.product_layout import product_layout

    change_dir = Path(change_dir)
    root = Path(product_root) if product_root is not None else find_repo_root(change_dir)
    before = gate_code(change_dir)
    if before is None:
        return [f"{task} keeps the behaviour, and the `decomposed` gate that holds the code before it is not recorded"]
    layout = product_layout(root)
    allowed = _task_allowed_paths(change_dir, task)
    changed = changed_since(before, code_now(root, change_dir))
    if not [rel for rel in changed if path_is_listed(rel, allowed) and not layout.is_test(rel)]:
        return [f"{task} changed no product file of its allowed_paths since the `decomposed` gate: a task that keeps "
                "the behaviour still changes the product (a refactoring, a dependency)"]
    return []


__all__ = [
    "KINDS", "Templates", "Target", "Run", "TestRunError", "config_errors", "templates_of", "load", "configured",
    "jvm_target", "tests_arguments", "fill", "report_options", "report_dirs", "clear_reports", "run", "run_check",
    "split_command", "missing_message", "declared_test_files", "file_targets", "id_targets", "in_files",
    "timeout_for", "timeout_message", "baseline_record", "lagging_reds", "gate_code", "tree_code", "changed_since", "code_now",
    "kept_tests_errors", "preserves_errors", "red_test_files", "freeze_base_tests", "named_test_files",
    "base_tests_errors",
]
