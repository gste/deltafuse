"""What each test did, read from the runner's JUnit XML: the classifier of 3.4 П3 (section 2).

Until 3.4 a Red was judged by what the runner's report said in its own ecosystem's words (pytest's
`<error>` is "never ran", Surefire's is "ran and threw") plus Python-only heuristics over the test's
source. Now every test of the report gets one outcome, the same for Surefire, Gradle and pytest:

* ``passed``, ``skipped`` (pytest's xfail too);
* ``not-run`` - collection, a fixture, a class-level setup (`@BeforeAll`, `initializationError`);
* ``assertion`` - an assertion failed (Surefire's `<failure>`; an `AssertionError`-like type for
  Gradle; `AssertionError` or `Failed` for pytest);
* ``exception`` - anything else that was thrown, with the top frame of the project that threw it:
  ``product`` (a code root, not on the test side), ``test`` (the test or a helper of it), or
  ``outside`` (no frame of the project: the JDK, a library, the framework);
* ``absent`` - the Core selected the test and the report does not name it (`absent_cases`).

"Top" is the frame nearest to the throw: the first `at` line in Java, the last frame in Python.
Only the outer exception is read: a Java `Caused by:` and a Python section before the last "The above
exception..." / "During handling..." are shown to the human (`cause`), never judged.

A test id is the one the Core always used: `[module/]pkg.Class[$Inner]::method` for the JVM (the
class from the `<testsuite name>`, `JvmClassNames`), `dotted.module[.Class]::name` for pytest. A
parametrized call (`adds(int, int)[1]`, `test_x[1-2]`) is its method; the method's outcome is the
worst of its calls.

This module only reads: nothing runs here (core/test_runs.py runs and calls it).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

KINDS = ("maven", "gradle", "pytest")

PASSED = "passed"
SKIPPED = "skipped"
NOT_RUN = "not-run"
ASSERTION = "assertion"
EXCEPTION = "exception"
ABSENT = "absent"

PRODUCT = "product"
TEST = "test"
OUTSIDE = "outside"

# The `red` field of a test in a Red record (section 2.4): what the test's failure means for Red.
RED_OK = ("assertion", "product")
REFUSED = ("test-code", "outside", "not-run", "absent")
# The worse outcome of two calls of one method stands for the method (a refusal over a Red, a Red
# over a pass, a pass over a skip).
_RANK = {"skipped": 0, "passed": 1, "assertion": 2, "product": 3, "test-code": 4, "outside": 5,
         "not-run": 6, "absent": 7}

JVM_SOURCE_SUFFIXES = (".java", ".kt", ".groovy", ".scala")


@dataclass(frozen=True)
class Case:
    """One test as the report shows it."""

    id: str
    outcome: str
    where: str | None = None  # for an exception: product | test | outside
    type: str = ""
    message: str = ""
    frame: str = ""  # `path:line` of the top frame of the project, when there is one
    cause: str = ""  # the first cause (Java `Caused by:`, Python's earlier section), for the human

    @property
    def red(self) -> str:
        """The test's verdict word: passed, skipped, assertion, product, test-code, outside, not-run,
        absent."""
        if self.outcome == EXCEPTION:
            return {PRODUCT: "product", TEST: "test-code"}.get(self.where or "", "outside")
        return self.outcome

    def as_record(self) -> dict[str, str]:
        out = {"id": self.id, "red": self.red}
        for key in ("type", "message", "frame", "cause"):
            value = getattr(self, key)
            if value:
                out[key] = value[:400]
        return out


def method_id(raw: str) -> str:
    """A test id with a parametrized call reduced to its method: `C::adds(int, int)[1]` -> `C::adds`,
    `m::test_x[1-2]` -> `m::test_x`."""
    cls, sep, name = raw.rpartition("::")
    if not sep:
        return raw
    for mark in ("(", "["):
        if mark in name:
            name = name.split(mark, 1)[0]
    return f"{cls}::{name.strip()}"


def merge(cases: dict[str, Case], case: Case) -> None:
    """Keep the worse of two cases of one id."""
    have = cases.get(case.id)
    if have is None or _RANK[case.red] > _RANK[have.red]:
        cases[case.id] = case


# --- the project's sources ----------------------------------------------------------------------


class SourceIndex:
    """The project's files as stack frames name them.

    A Java/Kotlin frame names a class and a file (`demo.Calc.add(Calc.java:2)`); the key is
    `<package as a path>/<file>` (`demo/Calc.java`). Under the standard layout (`src/<set>/<lang>/`)
    the key is the path below it; elsewhere the file's `package` line gives it. Python frames name a
    path relative to the product root. Only files under the code roots are the project: build
    output (`target/generated-sources`) and libraries are not in it.
    """

    _STD = re.compile(r"(?:^|/)src/[^/]+/(?:java|kotlin|groovy|scala)/")

    def __init__(self, root: Path | str | None, files: Iterable[str], layout=None) -> None:
        from deltafuse.core.product_layout import ProductLayout

        self.root = Path(root) if root is not None else None
        self.layout = layout if layout is not None else ProductLayout(root=self.root)
        self.files = {str(f).replace("\\", "/") for f in files}
        self._jvm: dict[str, list[str]] = {}
        for rel in sorted(self.files):
            if not rel.endswith(JVM_SOURCE_SUFFIXES):
                continue
            self._jvm.setdefault(self._jvm_key(rel), []).append(rel)

    @classmethod
    def of_product(cls, root: Path | str) -> "SourceIndex":
        from deltafuse.core.product_layout import product_layout

        layout = product_layout(root)
        return cls(root, layout.code_files(), layout)

    def _jvm_key(self, rel: str) -> str:
        found = self._STD.search(rel)
        if found:
            return rel[found.end():]
        name = rel.rsplit("/", 1)[-1]
        package = ""
        if self.root is not None:
            from deltafuse.core.test_reports import jvm_source_classes

            package = jvm_source_classes(self.root / rel)[0]
        return (package.replace(".", "/") + "/" if package else "") + name

    def jvm_file(self, cls: str, filename: str, module: str = "") -> str | None:
        """The project file of a Java/Kotlin frame, or None when it is not the project's."""
        package = cls.split("$", 1)[0].rpartition(".")[0]
        key = (package.replace(".", "/") + "/" if package else "") + filename
        found = self._jvm.get(key) or []
        if len(found) > 1:
            mine = [rel for rel in found if self._module_of(rel) == module]
            found = mine or found
        return found[0] if found else None

    def _module_of(self, rel: str) -> str:
        found = self._STD.search(rel)
        start = found.start() + (1 if found and rel[found.start()] == "/" else 0) if found else 0
        return rel[:start] if found else ""

    def py_file(self, raw: str) -> str | None:
        """The project file of a Python frame path (relative to the product root, or absolute)."""
        path = raw.strip().replace("\\", "/")
        if self.root is not None:
            try:
                p = Path(path)
                if p.is_absolute():
                    path = p.resolve().relative_to(self.root.resolve()).as_posix()
            except (ValueError, OSError):
                return None
        path = path.removeprefix("./")
        return path if path in self.files else None

    def side(self, rel: str) -> str:
        return TEST if self.layout.is_test(rel) else PRODUCT


# --- frames ---------------------------------------------------------------------------------------

# `at [loader/][module@version/]pkg.Class$Inner.method(File.java:12)`
_JAVA_FRAME = re.compile(r"^\s*at\s+(?:[^\s(]*/)?([\w$.]+)\.([\w$<>-]+)\(([^)]*)\)")
_JAVA_SECTION_END = re.compile(r"^\s*(?:Caused by|Suppressed):\s*(.*)")
# pytest --tb=long: `tests/test_x.py:5: ` or `src/calc.py:2: NotImplementedError` at a frame's end
_PY_LONG = re.compile(r"^(\S(?:.*?\S)?\.py):(\d+):(?:\s+in\s+\S+|\s+([\w.]+))?\s*$")
# the native traceback: `  File "src/calc.py", line 2, in add`
_PY_NATIVE = re.compile(r'^\s*File "([^"]+\.py)", line (\d+)')
_PY_SECTIONS = re.compile(
    r"^\s*(?:The above exception was the direct cause of the following exception:|"
    r"During handling of the above exception, another exception occurred:)\s*$",
    re.MULTILINE,
)
_PY_TYPE_LINE = re.compile(r"^\s*(?:E\s+)?([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Failed|"
                           r"StopIteration|GeneratorExit))\b:?\s?(.*)$")


def java_frames(text: str) -> tuple[list[tuple[str, str, str]], str]:
    """(frames of the outer exception as (class, file, line), its first `Caused by:`)."""
    frames: list[tuple[str, str, str]] = []
    cause = ""
    for line in (text or "").splitlines():
        end = _JAVA_SECTION_END.match(line)
        if end:
            if line.lstrip().startswith("Caused by") and not cause:
                cause = end.group(1).strip()
            if frames or line.lstrip().startswith("Caused by"):
                break
            continue
        found = _JAVA_FRAME.match(line)
        if found:
            where = found.group(3)
            filename, _, number = where.partition(":")
            frames.append((found.group(1), filename.strip(), number.strip()))
    # A cause further down still interests the human when the outer exception had frames.
    if not cause:
        rest = (text or "").split("Caused by:", 1)
        if len(rest) == 2:
            cause = rest[1].strip().splitlines()[0] if rest[1].strip() else ""
    return frames, cause


def python_frames(text: str) -> tuple[list[tuple[str, str]], str, str, str]:
    """(frames of the outer exception as (path, line) from the call to the throw, its type, its
    message, the earlier section's exception line)."""
    sections = _PY_SECTIONS.split(text or "")
    outer = sections[-1]
    cause = ""
    if len(sections) > 1:
        earlier = [line for line in sections[-2].splitlines() if _PY_TYPE_LINE.match(line)]
        cause = earlier[-1].strip().removeprefix("E").strip() if earlier else ""
    frames: list[tuple[str, str]] = []
    exc_type = ""
    for line in outer.splitlines():
        long_form = _PY_LONG.match(line.strip())
        if long_form:
            frames.append((long_form.group(1), long_form.group(2)))
            if long_form.group(3):
                exc_type = long_form.group(3)
            continue
        native = _PY_NATIVE.match(line)
        if native:
            frames.append((native.group(1), native.group(2)))
    message = ""
    for line in reversed(outer.splitlines()):
        typed = _PY_TYPE_LINE.match(line)
        if typed and (not exc_type or typed.group(1).rsplit(".", 1)[-1] == exc_type.rsplit(".", 1)[-1]):
            exc_type = exc_type or typed.group(1)
            message = typed.group(2).strip()
            break
    return frames, exc_type, message, cause


def _top_java(frames: list[tuple[str, str, str]], index: SourceIndex, module: str) -> tuple[str, str]:
    for cls, filename, number in frames:
        if not filename or filename in ("Unknown Source", "Native Method", "<generated>"):
            continue
        rel = index.jvm_file(cls, filename, module)
        if rel is not None:
            return index.side(rel), f"{rel}:{number}" if number else rel
    return OUTSIDE, ""


def _top_python(frames: list[tuple[str, str]], index: SourceIndex) -> tuple[str, str]:
    for raw, number in reversed(frames):
        rel = index.py_file(raw)
        if rel is not None:
            return index.side(rel), f"{rel}:{number}"
    return OUTSIDE, ""


# Gradle writes `<failure>` for every throwable: the type says whether it is an assertion.
_JVM_ASSERTION_TYPES = frozenset({
    "java.lang.AssertionError", "org.opentest4j.AssertionFailedError", "org.opentest4j.MultipleFailuresError",
    "junit.framework.AssertionFailedError", "junit.framework.ComparisonFailure", "org.junit.ComparisonFailure",
    "kotlin.AssertionError", "org.assertj.core.error.AssertJMultipleFailuresError",
    "org.assertj.core.api.SoftAssertionError",
})
_PY_ASSERTION_TYPES = frozenset({"AssertionError", "Failed"})


def _jvm_is_assertion(exc_type: str) -> bool:
    exc_type = exc_type.strip()
    return exc_type in _JVM_ASSERTION_TYPES or exc_type.endswith(("AssertionError", "AssertionFailedError",
                                                                     "ComparisonFailure"))


def _class_level(case: ET.Element) -> bool:
    from deltafuse.core.test_reports import _class_level as class_level

    return class_level(case)


def classify(case: ET.Element, case_id: str, *, kind: str, index: SourceIndex, module: str = "") -> Case:
    """One `<testcase>` as a Case."""
    if case.find("skipped") is not None:
        return Case(case_id, SKIPPED)
    failure, error = case.find("failure"), case.find("error")
    node = failure if failure is not None else error
    if node is None:
        return Case(case_id, PASSED)
    text = node.text or ""
    message = (node.get("message") or "").strip()
    if kind == "pytest":
        if failure is None:  # pytest's `<error>`: collection or a fixture kept the test from running
            return Case(case_id, NOT_RUN, type=(node.get("type") or ""), message=message)
        frames, exc_type, msg, cause = python_frames(text)
        if not exc_type and message.startswith("assert"):
            exc_type = "AssertionError"
        if not exc_type:
            head = re.match(r"^([A-Za-z_][\w.]*):\s", message)
            exc_type = head.group(1) if head else ""
        message = msg or message
        if exc_type.rsplit(".", 1)[-1] in _PY_ASSERTION_TYPES:
            return Case(case_id, ASSERTION, type=exc_type, message=message, cause=cause)
        where, frame = _top_python(frames, index)
        return Case(case_id, EXCEPTION, where, type=exc_type, message=message, frame=frame, cause=cause)
    # Surefire, Failsafe, Gradle
    exc_type = (node.get("type") or "").strip()
    if _class_level(case):
        return Case(case_id, NOT_RUN, type=exc_type, message=message)
    frames, cause = java_frames(text)
    if not exc_type:
        first = text.strip().splitlines()[0] if text.strip() else ""
        exc_type = first.split(":", 1)[0].strip()
    assertion = failure is not None if kind == "maven" else _jvm_is_assertion(exc_type)
    if assertion:
        return Case(case_id, ASSERTION, type=exc_type, message=message, cause=cause)
    where, frame = _top_java(frames, index, module)
    return Case(case_id, EXCEPTION, where, type=exc_type, message=message, frame=frame, cause=cause)


# --- one report file --------------------------------------------------------------------------------


def read_cases(path: Path, *, kind: str, index: SourceIndex, root: Path | None = None,
               class_names=None) -> dict[str, Case]:
    """Every `<testcase>` of one JUnit XML file. Only `<testcase>` is read: Surefire's
    `<properties>` hold an absolute classpath with the user's name (B-12) and never reach a record."""
    from deltafuse.core.test_reports import _case_id, _cases_with_suites, _report_module_dir, jvm_module_prefix

    if kind not in KINDS:
        raise ValueError(f"unknown report kind {kind!r}; expected one of {KINDS}")
    try:
        xml_root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return {}
    prefix = module = ""
    if kind != "pytest" and root is not None:
        try:
            rel = Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
        except ValueError:
            rel = ""
        prefix = jvm_module_prefix(rel)
        try:
            module = _report_module_dir(Path(path)).resolve().relative_to(Path(root).resolve()).as_posix()
            module = "" if module == "." else module + "/"
        except ValueError:
            module = ""
    out: dict[str, Case] = {}
    for case, suite in _cases_with_suites(xml_root):
        classname = None
        if class_names is not None and kind != "pytest":
            classname = class_names((case.get("classname") or "").strip(), suite, Path(path))
        raw = _case_id(case, classname)
        if not raw:
            continue
        got = classify(case, prefix + method_id(raw), kind=kind, index=index, module=module)
        if got.outcome == NOT_RUN and kind != "pytest" and classname is not None and _class_level(case):
            got = replace(got, id=f"{prefix}{classname}::")
        merge(out, got)
    return out


def read_files(paths: Iterable[Path], *, kind: str, root: Path, index: SourceIndex | None = None) -> dict[str, Case]:
    """The cases of several report files of one run, merged by id."""
    from deltafuse.core.test_reports import JvmClassNames

    index = index if index is not None else SourceIndex.of_product(root)
    class_names = JvmClassNames(root) if kind != "pytest" else None
    out: dict[str, Case] = {}
    for path in paths:
        for case in read_cases(Path(path), kind=kind, index=index, root=root, class_names=class_names).values():
            merge(out, case)
    return out


def absent_cases(selected: Iterable[str], cases: dict[str, Case]) -> dict[str, Case]:
    """The selected tests the report does not name, as `absent`."""
    return {tid: Case(tid, ABSENT) for tid in selected if tid not in cases}


def red_errors(case: Case) -> str:
    """Why a test of the task is not Red, in the words of section 2.4; '' when it is (or passed)."""
    word = case.red
    if word in RED_OK or word in (PASSED, SKIPPED):
        return ""
    if word == "test-code":
        return (f"{case.id} threw {case.type or 'an exception'}"
                + (f" ({case.message[:160]})" if case.message else "")
                + (f" at {case.frame}" if case.frame else "")
                + ", in the test's own code or its environment, not in the product: make the test fail on an "
                "assertion about the product's behaviour; if a symbol of the product is missing, write a stub "
                "that throws in the task's allowed_paths")
    if word == "outside":
        return (f"{case.id} threw {case.type or 'an exception'}"
                + (f" ({case.message[:160]})" if case.message else "")
                + " with no frame of the project's code in it - the framework, a library or the environment"
                + (f"; first cause: {case.cause[:200]}" if case.cause else ""))
    if word == "not-run":
        return (f"{case.id} could not run (collection, compilation, a fixture or a class-level setup)"
                + (f": {case.message[:160]}" if case.message else ""))
    return f"{case.id} was selected and the runner's report does not name it"


__all__ = [
    "KINDS", "Case", "SourceIndex", "method_id", "merge", "classify", "read_cases", "read_files", "absent_cases",
    "java_frames", "python_frames", "red_errors", "RED_OK", "REFUSED",
]
