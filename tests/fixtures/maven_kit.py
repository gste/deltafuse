"""The lifecycle driver on a Maven product (3.4 П3, section 13): `demo.Calc` with a stub per task.

`MavenDriver` is the П9 driver (`next --json` -> the action -> `done`) with the kit's product, oracle
and implementation in Java: a JUnit 5 module built offline (`mvn -o`) with the plugins the suite already
uses, `workflow.tests` of kind `maven`. Each task is one method of `demo.Calc`: Declare writes the stub
that throws `UnsupportedOperationException` and the test `demo.<Task>Test`; Implement makes the method
return its value. П2's Maven e2e uses the same kit (`maven_product`, `MavenDriver`).

Skipped without Maven, a JDK, or the plugins in the local repository (`needs_maven`): no network.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
import yaml

from tests.fixtures.evidence_kit import pom, write
from tests.fixtures.lifecycle_driver import REPO_ROOT, Driver, Plan, Task, git

MAVEN_TESTS = {"kind": "maven", "suite": "mvn -o -B -q test",
               "select": "mvn -o -B -q test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}",
               "check": "python {script}"}
_PLUGINS = ("maven-surefire-plugin/3.5.4", "maven-compiler-plugin/3.14.1", "maven-resources-plugin/3.3.1",
            "maven-jar-plugin/3.4.1")


def maven_ready() -> bool:
    """Maven and a JDK on PATH, and the plugins the kit's pom names in the local repository."""
    if shutil.which("mvn") is None or shutil.which("java") is None:
        return False
    repo = Path(os.environ.get("MAVEN_REPO_LOCAL") or Path.home() / ".m2" / "repository")
    plugins = repo / "org" / "apache" / "maven" / "plugins"
    junit = repo / "org" / "junit" / "jupiter" / "junit-jupiter" / "5.12.2"
    return junit.is_dir() and all((plugins / p).is_dir() for p in _PLUGINS)


needs_maven = pytest.mark.skipif(not maven_ready(), reason="needs Maven, a JDK and the kit's plugins offline")


def method_of(task: Task) -> str:
    return "op" + task.tid.split("-")[-1]


def calc_source(methods: dict[str, str]) -> str:
    """`demo.Calc` with each method returning its body's value (`"throw"` for the stub)."""
    body = "".join(
        f"  public int {name}() {{ "
        + ("throw new UnsupportedOperationException(\"todo\");" if value == "throw" else f"return {value};")
        + " }\n"
        for name, value in sorted(methods.items())
    )
    return "package demo;\npublic class Calc {\n  public int base() { return 1; }\n" + body + "}\n"


def maven_product(root: Path, *, tests: dict | None = None, base_test: str | None = None,
                  module: str = "") -> Path:
    """An installed Maven product in a git repository: spec, catalog, `demo.Calc`, one passing test.\n    With *module*, a reactor of two modules: `demo.Calc` in *module*, `other.Other` and its passing\n    test in `lib` - a task's selection reaches both, the Core reads the reports of both."""
    from deltafuse.core.installer import install

    root.mkdir(parents=True)
    base = root / module if module else root
    if module:
        write(root / "pom.xml", pom("parent", packaging="pom", modules=(module, "lib")))
        write(base / "pom.xml", pom(module, parent="parent"))
        write(root / "lib/pom.xml", pom("lib", parent="parent"))
        write(root / "lib/src/main/java/other/Other.java",
              "package other;\npublic class Other { public int two() { return 2; } }\n")
        write(root / "lib/src/test/java/other/OtherTest.java",
              "package other;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
              "class OtherTest {\n  @Test void two() { assertEquals(2, new Other().two()); }\n}\n")
    else:
        write(root / "pom.xml", pom("demo"))
    install(target_dir=root, framework_root=REPO_ROOT)
    write(root / "docs/spec/core.md", "# Core\n\n## REQ-01\n\nThe system MUST calculate.\n")
    write(root / "docs/spec/_capabilities.yaml", yaml.safe_dump({
        "schema_version": 3,
        "domains": {"system": {"summary": "Core system", "capabilities": {
            "core": {"summary": "Core capability", "spec": ["docs/spec/core.md"], "code_roots": ["src"]},
        }}},
    }, sort_keys=False))
    write(base / "src/main/java/demo/Calc.java", calc_source({}))
    write(base / "src/test/java/demo/BaseTest.java", base_test or (
        "package demo;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
        "class BaseTest {\n  @Test void base() { assertEquals(1, new Calc().base()); }\n}\n"))
    config = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    data.setdefault("workflow", {})["tests"] = dict(tests or MAVEN_TESTS)
    data["workflow"]["code_roots"] = (["*/src/**", "*/pom.xml", "pom.xml"] if module else ["src/**", "pom.xml"])
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    gitignore = root / ".gitignore"
    gitignore.write_text((gitignore.read_text(encoding="utf-8") if gitignore.is_file() else "") + "target/\n",
                         encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "baseline")
    return root


class MavenDriver(Driver):
    """The П9 driver with a Java product: a task's oracle is `demo.<Task>Test`, its stub and its
    implementation a method of `demo.Calc`. `oracle_body` and `implementation` can be replaced per
    scenario (an environment failure, a framework failure, a Green with no product change)."""

    def __init__(self, root: Path, plan: Plan, *, module: str = "") -> None:
        super().__init__(root, plan)
        self.methods: dict[str, str] = {}
        self.oracle_body: dict[str, str] = {}
        self.prefix = f"{module}/" if module else ""

    @property
    def calc(self) -> str:
        return f"{self.prefix}src/main/java/demo/Calc.java"

    def test_path(self, task: Task) -> str:
        return f"{self.prefix}src/test/java/demo/{self.test_class(task)}.java"

    def test_class(self, task: Task) -> str:
        return "T" + task.tid.split("-")[-1] + "Test"

    def oracle(self, task: Task) -> str:
        name = method_of(task)
        cls = self.test_class(task)
        rel = self.test_path(task)
        path = self.root / rel
        if not path.is_file():
            self.methods.setdefault(name, "throw")  # Declare writes the stub the test needs
            write(self.root / self.calc, calc_source(self.methods))
            body = self.oracle_body.get(task.tid) or f"assertEquals(7, new Calc().{name}());"
            write(path, "package demo;\nimport org.junit.jupiter.api.Test;\n"
                        "import static org.junit.jupiter.api.Assertions.*;\n"
                        f"class {cls} {{\n  @Test void works() {{ {body} }}\n}}\n")
        return rel

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        self.methods[method_of(task)] = "7" if correctly else "8"
        write(self.root / self.calc, calc_source(self.methods))

    def act(self, data):  # the tasks' paths are Java files
        req = data.get("requirement") or {}
        if req.get("id") == "decomposed.tasks":
            ref = "docs/spec/core.md#REQ-02" if self.plan.spec_change else "docs/spec/core.md#REQ-01"
            for task in self.plan.tasks:
                test = self.test_path(task)
                self.write("task", {"identity": task.tid, "fields": {
                    "slice": "SLICE-01", "title": f"Do {task.tid}", "kind": "feature",
                    "depends_on": task.depends_on, "requirement_delta": task.delta, "spec_refs": [ref],
                    "design_ref": None, "allowed_paths": [self.calc, test],
                    "forbidden_paths": []},
                    "body": f"{task.tid}. Oracle: {test}."})
            return []
        return super().act(data)
