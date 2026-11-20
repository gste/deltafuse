"""How the JVM and pytest reports name their tests, and where a test's file is (3.4 П3).

What is left of the reader of 3.3: the class a Surefire/Gradle `<testcase>` belongs to
(`JvmClassNames`, FE-5), the module prefix of a multi-module build (df-evidence #5), the walk to
every report directory of the product (FE-9), and whether a test id names a test of a given file.
Each test's outcome is read by core/junit.py; the Core builds and runs the commands itself
(core/test_runs.py), so nothing here reads a command any more.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path


# Where Surefire, Failsafe and Gradle leave their XML without being asked, inside a module's
# build directory: `target/surefire-reports`, `target/failsafe-reports`, `build/test-results/<task>`.
JVM_REPORT_DIRS = {"target": ("surefire-reports", "failsafe-reports"), "build": ("test-results/*",)}


def jvm_report_files(repo_root: Path) -> list[Path]:
    """Every `TEST-*.xml` a Maven or Gradle build left in a module of the product, sorted.

    Audit 2026-11-17 (FE-9): the reports were looked for with five fixed globs - the root module
    and modules one directory down, Failsafe in the root only - so an integration test of a module
    was never read, and a module two directories deep (`services/calc`) reported no test at all.
    The tree is walked instead: every `target/` and `build/` directory of the product, at any
    depth, caches and dependency folders aside. A build directory is not walked into further.
    """
    import os

    from deltafuse.core.product_layout import EXCLUDED_DIRS

    found: list[Path] = []
    for dirpath, dirnames, _filenames in os.walk(repo_root):
        here = Path(dirpath)
        for build_dir in [d for d in dirnames if d in JVM_REPORT_DIRS]:
            for pattern in JVM_REPORT_DIRS[build_dir]:
                found += (here / build_dir).glob(f"{pattern}/TEST-*.xml")
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS and d not in JVM_REPORT_DIRS)
    return sorted(found)


def _case_id(case: ET.Element, classname: str | None = None) -> str:
    classname = (case.get("classname") or "").strip() if classname is None else classname
    name = (case.get("name") or "").strip()
    return f"{classname}::{name}" if classname else name


def _cases_with_suites(root: ET.Element) -> list[tuple[ET.Element, str]]:
    """Every `<testcase>` with the `name` of the `<testsuite>` it stands in (`` when in none)."""
    out: list[tuple[ET.Element, str]] = []
    seen: set[int] = set()
    for suite in root.iter("testsuite"):
        for case in suite.findall("testcase"):
            seen.add(id(case))
            out.append((case, (suite.get("name") or "").strip()))
    out += [(case, "") for case in root.iter("testcase") if id(case) not in seen]
    return out


def _class_level(case: ET.Element) -> bool:
    """A JVM testcase that stands for its class, not a method: no name, the class's own name,
    or JUnit 4's `initializationError`."""
    name = (case.get("name") or "").strip()
    classname = (case.get("classname") or "").strip()
    return not name or name == classname or name == classname.rsplit(".", 1)[-1] or name == "initializationError"


_JVM_BINARY_NAME = re.compile(r"^[^\W\d][\w$]*(?:\.[^\W\d][\w$]*)*$")


_JVM_PACKAGE = re.compile(r"(?m)^\s*package\s+([\w.]+)")


_JVM_TYPE = re.compile(r"\b(?:class|interface|object|enum|record)\s+([^\W\d]\w*)")


JVM_BUILD_FILES = ("pom.xml", "build.gradle", "build.gradle.kts")


def jvm_source_classes(path: Path) -> tuple[str, set[str]]:
    """(package, the names of the types declared in it) of a JVM source file; the file's own
    name is always one of them. ("", {stem}) when the file cannot be read."""
    names = {path.name.rsplit(".", 1)[0]}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", names
    package = _JVM_PACKAGE.search(text)
    names.update(_JVM_TYPE.findall(text))
    return (package.group(1) if package else ""), names


class JvmClassNames:
    """The class a Surefire or Gradle `<testcase>` belongs to.

    Audit 2026-11-17 (FE-5): the id was `classname::name` as written, and with a JUnit 5
    `@DisplayName` on the class Surefire writes the display name into `classname`
    (`Calculator works::adds`). The class is the `<testsuite name>` - one report file per
    top-level class. A `classname` is kept when it is that class or one nested in it
    (`demo.CalcTest$Inner`), or when a source file of the module declares a class of that name
    (a JUnit 4 suite reports other classes' tests); anything else is a display name.
    """

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self._known: dict[tuple[Path, str], bool] = {}

    def __call__(self, classname: str, suite: str, report: Path) -> str:
        if not suite or classname == suite or classname.startswith(suite + "$"):
            return classname
        if _JVM_BINARY_NAME.match(classname) and self._declared(_report_module_dir(report), classname):
            return classname
        return suite

    def _declared(self, module: Path, classname: str) -> bool:
        key = (module, classname)
        if key not in self._known:
            top = classname.split("$", 1)[0]
            package, _, simple = top.rpartition(".")
            self._known[key] = any(
                jvm_source_classes(path)[0] == package
                for path in _jvm_sources_named(module, simple)
            )
        return self._known[key]


def _report_module_dir(report: Path) -> Path:
    """The module a report file belongs to: the directory holding its `target/` or `build/`."""
    for parent in report.parents:
        if parent.name in {"target", "build"}:
            return parent.parent
    return report.parent


def _jvm_sources_named(module: Path, simple: str) -> list[Path]:
    """Source files `<simple>.<java|kt|...>` under *module*, build products and caches aside."""
    import os

    from deltafuse.core.product_layout import EXCLUDED_DIRS

    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(module):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and d not in {"target", "build"}]
        found += [Path(dirpath, f"{simple}{suffix}") for suffix in JVM_TEST_SUFFIXES if f"{simple}{suffix}" in filenames]
    return found


def jvm_module_prefix(rel: str) -> str:
    """`a/` for a report or source under module `a` (`a/target/...`, `a/src/test/...`); `` for
    the root module.

    Audit 2026-11-16 (df-evidence #5): the reports of a multi-module build were merged by
    `class::method`, so a passing test of the same name in another module overwrote the failing
    Red test. A module's test ids carry the module; a single-module product's are unchanged.
    """
    parts = rel.replace("\\", "/").split("/")
    for i, part in enumerate(parts):
        if part in {"target", "build"} or parts[i:i + 2] == ["src", "test"]:
            return "/".join(parts[:i]) + "/" if i else ""
    return ""


JVM_TEST_SUFFIXES = (".java", ".kt", ".groovy", ".scala")


_JVM_TEST_ROOT = re.compile(r"(?:^|/)src/test/[^/]+/")


def _pytest_id_in(test_id: str, rel: str) -> bool:
    """A pytest JUnit id (`dotted.module[.Class]::name`, or a bare module for a collection
    error) names a test of *rel*. The dotted part is relative to pytest's rootdir, so a trailing
    part of the module path must start it (the reading oracle._resolve uses)."""
    if not rel.endswith(".py"):
        return False
    classname, sep, _name = test_id.rpartition("::")
    dotted = (classname if sep else test_id).split("[", 1)[0]
    cparts = [p for p in dotted.split(".") if p]
    mparts = rel[:-3].split("/")
    return any(cparts[:k] == mparts[-k:] for k in range(len(mparts), 0, -1))


def _jvm_module_of(rel: str, repo_root: Path | None) -> str:
    """The module prefix of a JVM source file: by its path when it follows the standard layout
    (`<module>/src/test/...`), else the nearest directory above it with a build file."""
    rel = rel.replace("\\", "/")
    if _JVM_TEST_ROOT.search(rel) or repo_root is None:
        return jvm_module_prefix(rel)
    parts = rel.split("/")[:-1]
    for depth in range(len(parts), 0, -1):
        if any((repo_root.joinpath(*parts[:depth]) / name).is_file() for name in JVM_BUILD_FILES):
            return "/".join(parts[:depth]) + "/"
    return ""


def _jvm_classes_of(rel: str, repo_root: Path | None = None) -> tuple[str, set[str]]:
    """(module prefix, the fully qualified classes) of a JVM test source file.

    The package is the one the file declares, and a Kotlin file may declare several classes
    under any file name; only when the file cannot be read is the class derived from its path
    under `src/test/<lang>/` (audit 2026-11-17, FE-5: a path was the only reading).
    """
    rel = rel.replace("\\", "/")
    stem = rel.rsplit(".", 1)[0]
    path = repo_root / rel if repo_root is not None else None
    if path is not None and path.is_file():
        package, names = jvm_source_classes(path)
        dot = package + "." if package else ""
        return _jvm_module_of(rel, repo_root), {dot + name for name in names}
    match = _JVM_TEST_ROOT.search(rel)
    start = match.end() if match else len(stem) - len(stem.rsplit("/", 1)[-1])
    return jvm_module_prefix(rel), {stem[start:].replace("/", ".")}


def _jvm_id_class(test_id: str) -> tuple[str, str]:
    """(module prefix, top-level class) of a JVM test id `[module/]pkg.Class[$Inner]::method`."""
    classname = test_id.split("::", 1)[0]
    prefix, _, classname = classname.rpartition("/")
    return (prefix + "/" if prefix else ""), classname.split("$", 1)[0]


def _jvm_id_in(test_id: str, rel: str, repo_root: Path | None = None) -> bool:
    if not rel.endswith(JVM_TEST_SUFFIXES):
        return False
    module, classes = _jvm_classes_of(rel, repo_root)
    id_module, id_class = _jvm_id_class(test_id)
    return module == id_module and id_class in classes


def test_in_files(test_id: str, files: list[str], family: str, repo_root: Path | None = None) -> bool:
    """True when *test_id*, as *family*'s report spells it, is a test of one of *files*."""
    if family == "jvm":
        return any(_jvm_id_in(test_id, rel, repo_root) for rel in files)
    return any(_pytest_id_in(test_id, rel) for rel in files)


test_in_files.__test__ = False  # a helper, not a test, for pytest collecting a module importing it
