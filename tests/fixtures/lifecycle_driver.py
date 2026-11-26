"""A Worker that only follows `deltafuse next` and `deltafuse done` (3.4 П9, section 7).

The driver loops: `next --json` -> the kit's action for the requirement it names (writing content
with `artifact write` and `evidence`) -> `done <change>`; on a halt it picks one of `halt.choices`
(3.4 П10: an artifact is written only from the `form` the requirement hands out - its placeholders
filled from the form's own choices and the scenario's preferred values; no field is named here)
by the scenario's plan and runs that choice's command - the human's `decide`. It records every
CLI command it ran, so a test can check that the lifecycle moved by `next`, `done` and the
halt's own commands alone.

The kit is a small Python product: `src/calc.py`, one pytest file per task under `tests/` and one
test that is there before the Change (`tests/test_base.py`), the specification in `docs/spec/core.md`.
The Core runs the tests itself from `workflow.tests` (3.4 П3): the driver writes a test and asks for
Red or Green, and `done` runs the whole suite where a gate needs it.
"""

from __future__ import annotations

import contextlib
import io
import json
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from deltafuse.cli import main
from deltafuse.core.installer import install

REPO_ROOT = Path(__file__).resolve().parents[2]
LIFECYCLE = ("next", "done", "decide", "return", "issue", "check")
CONTENT = ("artifact", "capability", "evidence", "new")


@dataclass
class Task:
    tid: str
    flag: str  # the line Implement adds to its file
    delta: str = "changes"  # changes | none | preserves (3.4 П4: no test, the whole suite before and after)
    depends_on: list[str] = field(default_factory=list)
    capability: str = "system.core"  # the slice it delivers
    ref: str | None = None  # the requirement it delivers (default: what the Change specified, else REQ-01)
    file: str = "src/calc.py"  # the product file Implement writes
    extra: list[str] = field(default_factory=list)  # more paths the task lists (a plan changed after a return)
    refs: list[str] = field(default_factory=list)  # more sections it delivers (`decomposed.delta` named them)


@dataclass
class Plan:
    """What the scenario does where the Worker's work or the human's answer is a choice."""

    # the Change's title; the Core gives its id (3.4 П6) - `answers` may name it as written here
    change: str
    intent: str = "feature"
    tasks: list[Task] = field(default_factory=lambda: [Task("TASK-001", "FEATURE_001 = True")])
    spec_change: bool = True
    # the kind of every claim Intake writes; with no specification change, an `expectation` asks the human at
    # the `spec` halt whether the requirements stand (3.4 П4), a `constraint` passes Specify without them
    claim_kind: str = "expectation"
    # the capability each claim is routed to, in claim order (one claim per task; default: the tasks')
    routes: list[str] | None = None
    # requirement id -> what the scenario does before the Worker's work for it (a human's edit)
    before: dict[str, Callable[["Driver"], None]] = field(default_factory=dict)
    # halt kind or requirement id -> the choice ids to take, one per time the halt is met
    answers: dict[str, list[str]] = field(default_factory=dict)
    # requirement id -> the issue the Worker raises there once (3.4 П5: `deltafuse issue`), e.g. a gap Verify found
    issues: dict[str, str] = field(default_factory=dict)
    # tasks whose first Implement fails against the oracle and is raised as an issue (3.4 П5: `deltafuse issue`)
    blocked_once: set[str] = field(default_factory=set)
    # an already-met oracle: the product holds the flags before Declare
    already_met: bool = False


class Driver:
    def __init__(self, root: Path, plan: Plan) -> None:
        self.root = root
        self.plan = plan
        self.change_id = plan.change  # the Core's id once `new` gave it (3.4 П6)
        self.change = root / "docs" / "changes" / plan.change
        self.commands: list[list[str]] = []
        self.done_exits: list[int] = []
        self.done_calls = 0
        self.verify_passes = 0
        self.spec_passes = 0
        self.analyze_passes = 0
        self.blocked_done: set[str] = set()
        self.answered: dict[str, int] = {}
        self.halts: list[dict[str, Any]] = []
        self.core_runs = 0
        self.checks: list[int] = []  # the exit of each `deltafuse check` `next` asked for (3.4 П6)

    # --- the CLI, recorded ------------------------------------------------------------------------

    def cli(self, *argv: str) -> tuple[int, str]:
        args = [str(a) for a in argv]
        self.commands.append(args)
        out = io.StringIO()
        # From the product root: a halt's commands name the Change by its product-relative path.
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = main(args)
            except SystemExit as ex:
                code = int(ex.code or 0)
        return code, out.getvalue()

    def json_of(self, *argv: str) -> tuple[int, dict[str, Any]]:
        code, out = self.cli(*argv, "--json")
        start, end = out.find("{"), out.rfind("}")
        return code, (json.loads(out[start:end + 1]) if start >= 0 else {})

    def next(self) -> tuple[int, dict[str, Any]]:
        return self.json_of("next", self.root)

    def done(self, *extra: str) -> tuple[int, dict[str, Any]]:
        self.done_calls += 1
        code, data = self.json_of("done", self.change, *extra)
        self.done_exits.append(code)
        self.commit(f"done {self.done_calls}")
        return code, data

    def write(self, kind: str, envelope: dict[str, Any]) -> None:
        tmp = self.root / ".deltafuse" / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        source = tmp / f"{kind}.json"
        source.write_text(json.dumps(envelope), encoding="utf-8")
        code, out = self.cli("artifact", "write", "--kind", kind, "--change", self.change, "--input", source)
        assert code == 0, f"artifact write {kind}: {out}"

    def evidence(self, phase: str, task: str | None, *, expect_ok: bool = True) -> None:
        flag = ["--task", task] if task else []
        code, out = self.cli("evidence", self.change, "--phase", phase, *flag)
        if expect_ok:
            assert code == 0, f"evidence {phase} {task}: {out}"

    def commit(self, label: str) -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "--no-verify", "--allow-empty", "-m", label)

    # --- the kit -----------------------------------------------------------------------------------

    def test_path(self, task: Task) -> str:
        return f"tests/test_{task.tid.lower().replace('-', '_')}.py"

    def paths(self, task: Task) -> list[str]:
        """Every file the task may write: its product file and its oracle - a `preserves` task (3.4 П4) its
        product file alone, it writes no test."""
        if task.delta == "preserves":
            return [task.file]
        return [task.file, self.test_path(task)]

    def oracle(self, task: Task) -> str:
        rel = self.test_path(task)
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file():
            path.write_text(
                "from pathlib import Path\n\n\ndef test_flag():\n"
                f"    assert {task.flag!r} in Path({task.file!r}).read_text(encoding='utf-8'), "
                f"'{task.tid} not implemented'\n",
                encoding="utf-8",
            )
        return rel

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        target = self.root / task.file
        target.parent.mkdir(parents=True, exist_ok=True)
        text = target.read_text(encoding="utf-8") if target.is_file() else ""
        line = task.flag if correctly else task.flag.replace("True", "False")
        if line not in text:
            target.write_text(text + line + "\n", encoding="utf-8")

    def task_of(self, tid: str | None) -> Task:
        return next(t for t in self.plan.tasks if t.tid == tid)

    def ref_of(self, task: Task) -> str:
        if task.ref:
            return task.ref
        return "docs/spec/core.md#REQ-02" if self.plan.spec_change else "docs/spec/core.md#REQ-01"

    # --- the form (3.4 П10, section 2.7) ------------------------------------------------------------

    def fill(self, form: dict[str, Any], prefer: list[Any], texts: list[str] = (), free: list[str] = (),
             items: int = 1) -> dict[str, Any]:
        """The form's input with every placeholder filled - no field is named here (3.4 П10 step 10).

        A placeholder with valid choices takes the scenario's preferred values among them (`prefer`, in
        turn; else the first valid one), a list of them every preferred one; a free text takes the next of
        `texts`; a free list takes `free`; a list holding one item to fill is that item `items` times."""
        choices = form.get("choices") or {}
        texts = list(texts)
        turns: dict[str, int] = {}

        def placeholder(value: Any) -> bool:
            return isinstance(value, str) and value.startswith("<") and value.endswith(">")

        def pick(key: str, many: bool) -> Any:
            valid = list(choices.get(key) or [])
            chosen = [v for v in prefer if v in valid]
            if many:
                return list(dict.fromkeys(chosen))
            if not chosen:
                return valid[0] if valid else None
            turn = turns.get(key, 0)
            turns[key] = turn + 1
            return chosen[turn % len(chosen)]

        def walk(key: str, value: Any) -> Any:
            if placeholder(value):
                return pick(key, False) if key in choices else (texts.pop(0) if texts else "As the scenario needs.")
            if isinstance(value, list) and len(value) == 1 and placeholder(value[0]):
                return pick(key, True) if key in choices else list(free)
            if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
                return [walk(key, value[0]) for _ in range(items)]
            if isinstance(value, dict):
                return {k: walk(k, v) for k, v in value.items()}
            return value

        return {k: walk(k, v) for k, v in (form.get("input") or {}).items()}

    def write_form(self, data: dict[str, Any], prefer: list[Any], texts: list[str] = (), free: list[str] = (),
                   identity: str | None = None, items: int = 1) -> None:
        form = data["form"]
        envelope = self.fill(form, prefer, texts, free, items)
        if identity is not None:
            envelope["identity"] = identity  # the scenario's own numbering of its tasks
        self.write(form["kind"], envelope)

    def act(self, data: dict[str, Any]) -> list[str]:
        """The Worker's work for the requirement `next` names; returns extra `done` arguments."""
        req = data.get("requirement") or {}
        rid, unit = req.get("id"), req.get("unit")
        if rid in self.plan.before:
            self.plan.before.pop(rid)(self)
        if rid in self.plan.issues:
            self.verify_passes += rid == "converged.done"
            code, out = self.cli("issue", self.change, "--note", self.plan.issues.pop(rid))
            assert code == 0, out
            return []
        if rid == "intake.request":
            # 3.4 П10: claims are Intake's typed input; the Core numbers them CR-001, CR-002, ...
            self.write_form(data, [self.plan.claim_kind], [f"{t.tid} works." for t in self.plan.tasks]
                            + ["Calculator operations.\n\n## Provenance\n\nTest."], items=len(self.plan.tasks))
        elif rid in ("analyzed.routing", "analyzed.changed"):
            self.analyze_passes += 1
            routes = self.plan.routes or [t.capability for t in self.plan.tasks]
            self.write_form(data, routes)
            # The slices the routing makes, each from the form `next` hands out for it, before `done`.
            while True:
                _, data = self.next()
                if (data.get("requirement") or {}).get("id") != "analyzed.slices":
                    break
                self.write_form(data, [], ["The calculator's operations."])
            if rid == "analyzed.changed":
                # 3.4 П5: back in Analyze by the human's return, the Worker changes what it returned (a slice's
                # prose here); the same routing and slices are refused (`analyzed.changed`).
                from deltafuse.core.model import form
                from deltafuse.core.protocol import FORM_KINDS

                kind = FORM_KINDS["analyzed.slices"]
                for sid in sorted({t.capability for t in self.plan.tasks}):
                    self.write_form({"form": form(kind, self.change, self.root, ident=sid)}, [],
                                    [f"The calculator's operations (pass {self.analyze_passes})."])
        elif rid == "specified.slice":
            self.spec_passes += 1
            if not self.plan.spec_change:
                return []  # the requirements stand: Specify writes nothing and says `done` (3.4 П4)
            files = (data["form"].get("context") or {}).get("spec_files") or {"docs/spec/core.md": []}
            rel, anchors = next(iter(files.items()))
            anchor = f"REQ-{len(anchors) + 1:02d}"
            spec = self.root / rel
            spec.write_text(spec.read_text(encoding="utf-8")
                            + f"\n## {anchor}\n\nTHE SYSTEM SHALL calculate (pass {self.spec_passes}).\n",
                            encoding="utf-8")
            self.write_form(data, [], [f"Adds {anchor} to {rel}."])
        elif rid in ("decomposed.tasks", "decomposed.changed", "decomposed.delta"):
            # 3.4 П5: a plan the human returned is changed (`decomposed.changed`): each task gains a file.
            for task in self.plan.tasks:
                if rid == "decomposed.changed" and task.delta != "preserves":
                    task.extra = [*task.extra, f"src/{task.tid.lower().replace('-', '_')}_more.py"]
                if rid == "decomposed.delta" and task.delta == "changes":
                    # 3.4 П5: each section the Change adds or modifies is cited by a task that delivers it
                    import re

                    for error in data.get("errors") or []:
                        task.refs += [r for r in re.findall(r"adds or modifies (\S+?),", error) if r not in task.refs]
                prefer = [task.capability, task.delta, self.ref_of(task), *task.refs, *task.depends_on]
                self.write_form(data, prefer, [f"Do {task.tid}", f"{task.tid}. Oracle: {self.test_path(task)}."],
                                [*self.paths(task), *task.extra], identity=task.tid)
        elif rid == "declared.red":
            task = self.task_of(unit)
            self.oracle(task)
            self.evidence("red", task.tid)
        elif rid == "declared.changed":
            # 3.4 П5: the human returned the task's oracle - the Worker declares another one and takes Red again.
            task = self.task_of(unit)
            path = self.root / self.oracle(task)
            path.write_text(path.read_text(encoding="utf-8").replace("not implemented", "not implemented yet"),
                            encoding="utf-8")
            self.evidence("red", task.tid)
        elif rid == "implemented.green":
            task = self.task_of(unit)
            if task.tid in self.plan.blocked_once and task.tid not in self.blocked_done:
                self.implement(task, correctly=False)
                self.evidence("green", task.tid, expect_ok=False)
                self.blocked_done.add(task.tid)
                code, out = self.cli("issue", self.change, "--task", task.tid, "--note",
                                     f"{task.tid}: the declared oracle cannot pass")
                assert code == 0, out
                return []
            self.implement(task)
            self.evidence("green", task.tid)
        elif rid == "implemented.preserves":
            # 3.4 П4: no Red, no Green - the product changes, every test stays; `done` runs the whole suite.
            self.implement(self.task_of(unit))
        elif rid == "converged.done":
            self.verify_passes += 1  # Verify reads the Core's summary (coverage.yaml) and says `done`
        elif req.get("owner") == "core":
            self.core_runs += 1  # the Core fulfils it itself (the whole suite) in the `done` that follows
        return []

    def answer(self, data: dict[str, Any]) -> bool:
        """The human's answer to a halt, by the plan; False when the plan stops here."""
        halt = data["halt"]
        req = (data.get("requirement") or {}).get("id")
        key = req if req in self.plan.answers else halt.get("kind")
        self.halts.append({"kind": halt.get("kind"), "requirement": req})
        picks = self.plan.answers.get(key) or []
        n = self.answered.get(key, 0)
        if not picks:
            return False
        choice_id = picks[min(n, len(picks) - 1)].replace(f":{self.plan.change}", f":{self.change_id}")
        self.answered[key] = n + 1
        choice = next(c for c in halt["choices"] if c["id"] == choice_id)
        argv = shlex.split(choice["command"].replace("<", "").replace(">", ""))
        assert argv[0] == "deltafuse", argv
        code, out = self.cli(*argv[1:])
        assert code == 0, f"{choice['command']}: {out}"
        self.commit(f"human: {choice_id}")
        return True

    # --- the loop ----------------------------------------------------------------------------------

    def open(self) -> Path:
        """`deltafuse new --title`: the Core gives the Change's id and path (3.4 П6)."""
        code, data = self.json_of("new", self.root, "--title", self.plan.change, "--intent", self.plan.intent)
        assert code == 0, data
        self.change_id, self.change = str(data["change"]), Path(data["path"])
        return self.change

    def run(self, *, limit: int = 60) -> dict[str, Any]:
        self.open()
        self.commit("new")
        for _ in range(limit):
            code, data = self.next()
            if data.get("halt"):
                if data["halt"]["kind"] == "done" or not self.answer(data):
                    return data
                continue
            assert code == 0, data
            if (data.get("requirement") or {}).get("id") == "product.check":
                # 3.4 П6: no Change is active and the tree has no check - the Worker runs `deltafuse check`
                self.checks.append(self.cli("check", self.root)[0])
                if len(self.checks) > 3:
                    return data
                continue
            extra = self.act(data)
            dcode, ddata = self.done(*extra)
            if not extra:
                # A refusal is planned only where the human answers next (a halt), or where the Worker proposed again
                # what the human returned (3.4 П5, `<gate>.changed`): it changes it next.
                rid_next = str((ddata.get("requirement") or {}).get("id") or "")
                changed = rid_next.endswith(".changed") or rid_next == "decomposed.delta"  # the Worker answers it next
                assert dcode == 0 or ddata.get("halt") is not None or changed, ddata
        raise AssertionError(f"the lifecycle did not end in {limit} steps; last: {data}")


def git(root: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=w", "-c", "user.email=w@x", *args],
                          cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def product(root: Path, *, already_met: list[str] | None = None) -> Path:
    """An installed Python product in a git repository: spec, catalog, `src/calc.py`."""
    root.mkdir(parents=True)
    install(target_dir=root, framework_root=REPO_ROOT)
    (root / "docs" / "spec").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "spec" / "core.md").write_text("# Core\n\n## REQ-01\n\nThe system MUST calculate.\n",
                                                   encoding="utf-8")
    (root / "docs" / "spec" / "_capabilities.yaml").write_text(yaml.safe_dump({
        "schema_version": 3,
        "domains": {"system": {"summary": "Core system", "capabilities": {
            "core": {"summary": "Core capability", "spec": ["docs/spec/core.md"], "code_roots": ["src"]},
        }}},
    }, sort_keys=False), encoding="utf-8")
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "calc.py").write_text("".join(line + "\n" for line in ["X = 1", *(already_met or [])]),
                                          encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_base.py").write_text("def test_base():\n    assert True\n", encoding="utf-8")
    config = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    py = Path(sys.executable).as_posix()
    data.setdefault("workflow", {})["tests"] = {"kind": "pytest", "suite": f"{py} -m pytest tests",
                                                "select": f"{py} -m pytest {{tests}}", "check": f"{py} {{script}}"}
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "baseline")
    return root


def lifecycle_kinds(commands: list[list[str]]) -> set[str]:
    return {argv[0] for argv in commands}


def archived(root: Path, change: str) -> Path:
    """The archive of a Change named by its id or by the title the driver opened it with (3.4 П6: the Core gives
    the id; `Plan.change` is the title)."""
    found = []
    for change_yaml in sorted((root / "docs" / "archive" / "changes").glob("*/change.yaml")):
        data = yaml.safe_load(change_yaml.read_text(encoding="utf-8")) or {}
        if change in {str(value) for value in data.values()}:  # its id, or its title
            found.append(change_yaml.parent)
    assert len(found) == 1, (change, found)
    return found[0]
