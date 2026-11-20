"""3.4 П3 step 2: the classifier reads each test's outcome from the runner's JUnit XML (section 2).

Synthetic Surefire and Gradle reports, and real pytest 9 reports (`--tb=long` and `--tb=native`) of a
small product, against the table of section 2.3: what threw, and where.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from deltafuse.core import junit
from deltafuse.core.product_layout import ProductLayout

JAVA_FILES = {
    "src/main/java/demo/Calc.java": "package demo;\npublic class Calc {}\n",
    "src/main/kotlin/demo/Fee.kt": "package demo\nfun fee(): Int = TODO()\n",
    "src/test/java/demo/CalcTest.java": "package demo;\nclass CalcTest {}\n",
    "src/test/java/demo/Fixtures.java": "package demo;\nclass Fixtures {}\n",
    "lib/odd/Where.java": "package demo.odd;\nclass Where {}\n",
    "a/src/main/java/demo/Calc.java": "package demo;\npublic class Calc {}\n",
    "b/src/main/java/demo/Calc.java": "package demo;\npublic class Calc {}\n",
    "target/generated-sources/openapi/demo/api/Api.java": "package demo.api;\nclass Api {}\n",
}


def _tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _index(root: Path, roots=("src/**", "lib/**", "a/src/**", "b/src/**")) -> junit.SourceIndex:
    (root / "pom.xml").write_text("<project/>", encoding="utf-8")  # `target/` beside it is build output
    layout = ProductLayout(root=root, code_roots=tuple(roots), configured=True)
    return junit.SourceIndex(root, layout.code_files(), layout)


def _case(body: str, name: str = "adds", classname: str = "demo.CalcTest") -> str:
    return f'<testcase name="{name}" classname="{classname}" time="0.01">{body}</testcase>'


def _surefire(path: Path, *cases: str, suite: str = "demo.CalcTest") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'<?xml version="1.0"?><testsuite name="{suite}" tests="{len(cases)}">'
        '<properties><property name="java.class.path" value="C:/Users/someone/.m2/x.jar"/></properties>'
        + "".join(cases) + "</testsuite>",
        encoding="utf-8",
    )
    return path


def _error(exc: str, msg: str, frames: list[str], *, tag: str = "error", caused: str = "") -> str:
    text = f"{exc}: {msg}\n" + "".join(f"\tat {f}\n" for f in frames) + caused
    return f'<{tag} message="{msg}" type="{exc}"><![CDATA[{text}]]></{tag}>'


JDK = ["java.base/jdk.internal.reflect.DirectMethodHandleAccessor.invoke(DirectMethodHandleAccessor.java:103)",
       "org.junit.platform.commons.util.ReflectionUtils.invokeMethod(ReflectionUtils.java:767)"]


@pytest.fixture
def java(tmp_path: Path) -> tuple[Path, junit.SourceIndex]:
    _tree(tmp_path, JAVA_FILES)
    return tmp_path, _index(tmp_path)


def _read(root: Path, index, *cases: str, kind: str = "maven", rel: str = "target/surefire-reports/TEST-demo.CalcTest.xml",
          suite: str = "demo.CalcTest") -> dict[str, junit.Case]:
    report = _surefire(root / rel, *cases, suite=suite)
    return junit.read_files([report], kind=kind, root=root, index=index)


def test_a_stub_that_throws_in_the_product_is_red(java):
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.UnsupportedOperationException", "todo",
                                            ["demo.Calc.add(Calc.java:2)", "demo.CalcTest.adds(CalcTest.java:5)", *JDK])))
    case = cases["demo.CalcTest::adds"]
    assert (case.outcome, case.where, case.red) == ("exception", "product", "product")
    assert case.frame == "src/main/java/demo/Calc.java:2"
    assert case.type == "java.lang.UnsupportedOperationException"
    assert junit.red_errors(case) == ""


def test_an_assertion_failure_is_red(java):
    root, index = java
    cases = _read(root, index, _case(_error("org.opentest4j.AssertionFailedError", "expected: &lt;5&gt; but was: &lt;4&gt;",
                                            ["demo.CalcTest.value(CalcTest.java:9)"], tag="failure"), name="value"))
    assert cases["demo.CalcTest::value"].red == "assertion"


def test_connection_refused_in_a_test_helper_is_the_tests_own_failure(java):
    """B-5: the helper lives in src/test, so the failure is the test's environment, not the product."""
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.IllegalStateException", "Connection refused",
                                            ["demo.Fixtures.connect(Fixtures.java:7)", "demo.CalcTest.env(CalcTest.java:12)"]),
                                     name="env"))
    case = cases["demo.CalcTest::env"]
    assert case.red == "test-code"
    assert case.frame == "src/test/java/demo/Fixtures.java:7"
    why = junit.red_errors(case)
    assert "IllegalStateException" in why and "Connection refused" in why and "Fixtures.java:7" in why
    assert "stub" in why and "allowed_paths" in why


def test_a_context_that_fails_with_no_project_frame_is_outside_even_with_a_product_cause(java):
    root, index = java
    caused = "Caused by: java.lang.IllegalArgumentException: bad bean\n\tat demo.Calc.init(Calc.java:4)\n"
    cases = _read(root, index, _case(_error(
        "java.lang.IllegalStateException", "Failed to load ApplicationContext",
        ["org.springframework.test.context.cache.DefaultCacheAwareContextLoaderDelegate.loadContext(Default.java:180)",
         *JDK], caused=caused), name="ctx"))
    case = cases["demo.CalcTest::ctx"]
    assert case.red == "outside"
    assert "IllegalArgumentException: bad bean" in case.cause
    assert "bad bean" in junit.red_errors(case)


def test_a_npe_on_the_test_line_is_the_tests(java):
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.NullPointerException",
                                            'Cannot invoke &quot;String.length()&quot; because the return value of &quot;demo.Calc.name()&quot; is null',
                                            ["demo.CalcTest.npe(CalcTest.java:15)", *JDK]), name="npe"))
    assert cases["demo.CalcTest::npe"].red == "test-code"


def test_a_lambda_of_the_product_is_the_product(java):
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.ArithmeticException", "/ by zero", [
        "demo.Calc.lambda$div$0(Calc.java:5)", "java.base/java.util.Optional.map(Optional.java:260)",
        "demo.Calc.div(Calc.java:5)", "demo.CalcTest.lambda(CalcTest.java:20)"]), name="lambda"))
    assert cases["demo.CalcTest::lambda"].frame == "src/main/java/demo/Calc.java:5"
    assert cases["demo.CalcTest::lambda"].red == "product"


def test_an_inner_class_and_a_kotlin_file_class_map_to_their_files(java):
    root, index = java
    cases = _read(root, index,
                  _case(_error("java.lang.UnsupportedOperationException", "x", ["demo.Calc$Inner.go(Calc.java:3)"]), name="inner"),
                  _case(_error("kotlin.NotImplementedError", "An operation is not implemented.",
                               ["demo.FeeKt.fee(Fee.kt:2)", "demo.CalcTest.fee(CalcTest.java:30)"]), name="fee"))
    assert cases["demo.CalcTest::inner"].frame == "src/main/java/demo/Calc.java:3"
    assert cases["demo.CalcTest::fee"].frame == "src/main/kotlin/demo/Fee.kt:2"
    assert cases["demo.CalcTest::fee"].red == "product"


def test_cglib_proxies_generated_code_and_the_jdk_are_skipped(java):
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.UnsupportedOperationException", "x", [
        "demo.Calc$$SpringCGLIB$$0.add(<generated>)", "demo.api.Api.call(Api.java:9)",
        "java.base/java.lang.Thread.run(Unknown Source)", "demo.Native.go(Native Method)",
        "demo.Calc.add(Calc.java:2)"])))
    assert cases["demo.CalcTest::adds"].frame == "src/main/java/demo/Calc.java:2"


def test_a_file_outside_the_standard_layout_is_found_by_its_package(java):
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.IllegalStateException", "x", ["demo.odd.Where.go(Where.java:2)"])))
    assert cases["demo.CalcTest::adds"].frame == "lib/odd/Where.java:2"


def test_two_modules_with_one_class_take_the_reports_module(java):
    root, index = java
    rel = "b/target/surefire-reports/TEST-demo.CalcTest.xml"
    cases = _read(root, index, _case(_error("java.lang.UnsupportedOperationException", "x", ["demo.Calc.add(Calc.java:2)"])),
                  rel=rel)
    assert cases["b/demo.CalcTest::adds"].frame == "b/src/main/java/demo/Calc.java:2"


def test_a_class_level_setup_is_not_run(java):
    root, index = java
    cases = _read(root, index, _case(_error("java.lang.IllegalStateException", "boom", ["demo.CalcTest.setUp(CalcTest.java:3)"]),
                                     name="demo.CalcTest"))
    assert [(c.id, c.red) for c in cases.values()] == [("demo.CalcTest::", "not-run")]


def test_parametrized_calls_are_their_method_and_the_worst_call_stands(java):
    root, index = java
    cases = _read(root, index,
                  _case("", name="adds(int, int)[1]"),
                  _case(_error("org.opentest4j.AssertionFailedError", "no", [], tag="failure"), name="adds(int, int)[2]"),
                  _case("", name="subs()"))
    assert {c.id: c.red for c in cases.values()} == {"demo.CalcTest::adds": "assertion", "demo.CalcTest::subs": "passed"}


def test_a_nested_class_keeps_its_binary_name(java):
    root, index = java
    cases = _read(root, index, _case("", name="adds", classname="demo.CalcTest$Inner"),
                  rel="target/surefire-reports/TEST-demo.CalcTest$Inner.xml", suite="demo.CalcTest$Inner")
    assert list(cases) == ["demo.CalcTest$Inner::adds"]


def test_skipped_and_passed(java):
    root, index = java
    cases = _read(root, index, _case("<skipped/>", name="later"), _case("", name="now"))
    assert {c.id: c.red for c in cases.values()} == {"demo.CalcTest::later": "skipped", "demo.CalcTest::now": "passed"}


def test_gradle_writes_failure_for_every_throwable_and_the_type_decides(java):
    root, index = java
    rel = "build/test-results/test/TEST-demo.CalcTest.xml"
    (root / "build.gradle").write_text("", encoding="utf-8")
    cases = _read(root, index,
                  _case(_error("java.lang.UnsupportedOperationException", "todo",
                               ["app//demo.Calc.add(Calc.java:2)", "app//demo.CalcTest.adds(CalcTest.java:5)"], tag="failure")),
                  _case(_error("org.opentest4j.AssertionFailedError", "no", ["app//demo.CalcTest.value(CalcTest.java:9)"],
                               tag="failure"), name="value"),
                  kind="gradle", rel=rel)
    assert cases["demo.CalcTest::adds"].red == "product"
    assert cases["demo.CalcTest::adds"].frame == "src/main/java/demo/Calc.java:2"
    assert cases["demo.CalcTest::value"].red == "assertion"


def test_the_classpath_properties_never_reach_a_case(java):
    root, index = java
    cases = _read(root, index, _case(""))
    assert "someone" not in repr(cases)


def test_absent_cases():
    assert junit.absent_cases(["a::x", "a::y"], {"a::x": junit.Case("a::x", "passed")}) == {"a::y": junit.Case("a::y", "absent")}
    assert "does not name it" in junit.red_errors(junit.Case("a::y", "absent"))


# --- pytest, as pytest 9 writes it --------------------------------------------------------------

PY_PRODUCT = {
    "src/calc/__init__.py": (
        "def add(a, b):\n    raise NotImplementedError('todo')\n\n"
        "def read_cfg():\n    return open('missing.cfg').read()\n\n"
        "def nothing():\n    return None\n"
    ),
    "tests/conftest.py": (
        "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))\n"
    ),
    "tests/helpers.py": "def connect():\n    raise ConnectionRefusedError('Connection refused')\n",
    "tests/test_calc.py": (
        "import pytest\nimport calc\nfrom helpers import connect\n\n"
        "def test_stub():\n    assert calc.add(2, 3) == 5\n\n"
        "def test_assert():\n    assert 1 == 2\n\n"
        "def test_env():\n    open('data/missing.json').read()\n\n"
        "def test_product_env():\n    calc.read_cfg()\n\n"
        "def test_missing_attr():\n    assert calc.cooldown() == 1\n\n"
        "def test_none():\n    assert calc.nothing().upper() == 'X'\n\n"
        "def test_own_type():\n    assert ({1} & (1,)) == {1}\n\n"
        "def test_helper():\n    connect()\n\n"
        "def test_fail():\n    pytest.fail('boom')\n\n"
        "def test_raises():\n    with pytest.raises(ValueError):\n        pass\n\n"
        "def test_lib():\n    import json\n    json.loads('{')\n\n"
        "@pytest.mark.parametrize('a,b', [(1, 2), (2, 3)])\n"
        "def test_param(a, b):\n    assert a + b == 3\n\n"
        "class TestInner:\n    def test_m(self):\n        assert calc.add(1, 1) == 2\n\n"
        "def test_chain():\n    try:\n        calc.add(1, 1)\n    except NotImplementedError as e:\n"
        "        raise ValueError('wrapped') from e\n\n"
        "@pytest.fixture\ndef broken():\n    raise RuntimeError('fixture')\n\n"
        "def test_fixture(broken):\n    pass\n\n"
        "@pytest.mark.skip\ndef test_skip():\n    pass\n\n"
        "@pytest.mark.xfail\ndef test_xfail():\n    assert False\n"
    ),
}


def _pytest_cases(root: Path, tb: str) -> dict[str, junit.Case]:
    _tree(root, PY_PRODUCT)
    report = root / "out.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", f"--junitxml={report}", tb, "-q",
                    "tests"], cwd=root, capture_output=True, env={**__import__("os").environ, "PYTEST_ADDOPTS": ""},
                   timeout=120)
    layout = ProductLayout(root=root)
    return junit.read_files([report], kind="pytest", root=root, index=junit.SourceIndex(root, layout.code_files(), layout))


EXPECTED_PY = {
    "tests.test_calc::test_stub": ("product", "src/calc/__init__.py:2"),
    "tests.test_calc::test_assert": ("assertion", ""),
    "tests.test_calc::test_env": ("test-code", "tests/test_calc.py:12"),
    "tests.test_calc::test_product_env": ("product", "src/calc/__init__.py:5"),
    "tests.test_calc::test_missing_attr": ("test-code", "tests/test_calc.py:18"),
    "tests.test_calc::test_none": ("test-code", "tests/test_calc.py:21"),
    "tests.test_calc::test_own_type": ("test-code", "tests/test_calc.py:24"),
    "tests.test_calc::test_helper": ("test-code", "tests/helpers.py:2"),
    "tests.test_calc::test_fail": ("assertion", ""),
    "tests.test_calc::test_raises": ("assertion", ""),
    "tests.test_calc::test_lib": ("test-code", "tests/test_calc.py:38"),
    "tests.test_calc::test_param": ("assertion", ""),
    "tests.test_calc.TestInner::test_m": ("product", "src/calc/__init__.py:2"),
    "tests.test_calc::test_chain": ("test-code", "tests/test_calc.py:52"),
    "tests.test_calc::test_fixture": ("not-run", ""),
    "tests.test_calc::test_skip": ("skipped", ""),
    "tests.test_calc::test_xfail": ("skipped", ""),
}


@pytest.mark.parametrize("tb", ["--tb=long", "--tb=native"])
def test_pytest_reports_are_read_the_same_in_the_long_and_the_native_form(tmp_path: Path, tb: str):
    cases = _pytest_cases(tmp_path, tb)
    got = {tid: (c.red, c.frame) for tid, c in cases.items()}
    if tb == "--tb=native":  # the native form names no frame for an assertion or `pytest.fail`; the verdict holds
        got = {tid: (red, frame if red not in ("assertion",) else "") for tid, (red, frame) in got.items()}
    assert got == EXPECTED_PY
    chain = cases["tests.test_calc::test_chain"]
    assert chain.type == "ValueError" and "NotImplementedError" in chain.cause
    assert cases["tests.test_calc::test_stub"].type == "NotImplementedError"


def test_a_frame_outside_the_product_root_is_not_the_project(tmp_path: Path):
    index = junit.SourceIndex(tmp_path, ["src/calc.py", "tests/test_x.py"])
    text = (f"{tmp_path.parent}/venv/site-packages/lib.py:3: \n" "tests/test_x.py:2: \n"
            f"{tmp_path.parent}/venv/site-packages/lib.py:9: KeyError\n")
    frames, exc, _msg, _cause = junit.python_frames(text)
    assert exc == "KeyError"
    assert junit._top_python(frames, index) == ("test", "tests/test_x.py:2")


def test_unknown_kind_is_refused(tmp_path: Path):
    with pytest.raises(ValueError):
        junit.read_cases(tmp_path / "x.xml", kind="npm", index=junit.SourceIndex(tmp_path, []))
