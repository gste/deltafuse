"""A Worker that only follows `deltafuse next` and `deltafuse done` (3.4 П9, section 7).

The driver loops: `next --json` -> the kit's action for the requirement it names (writing content
with `artifact write` and `evidence`) -> `done <change>`; on a halt it picks one of `halt.choices`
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
LIFECYCLE = ("next", "done", "decide")
CONTENT = ("artifact", "capability", "evidence", "new")


@dataclass
class Task:
    tid: str
    flag: str  # the line Implement adds to src/calc.py
    delta: str = "added"
    depends_on: list[str] = field(default_factory=list)


@dataclass
class Plan:
    """What the scenario does where the Worker's work or the human's answer is a choice."""

    change: str
    intent: str = "feature"
    tasks: list[Task] = field(default_factory=lambda: [Task("TASK-001", "FEATURE_001 = True")])
    spec_change: bool = True
    # halt kind or requirement id -> the choice ids to take, one per time the halt is met
    answers: dict[str, list[str]] = field(default_factory=dict)
    # the outcomes verification.md records, one per Verify pass (the last one repeats)
    outcomes: list[str] = field(default_factory=lambda: ["converged"])
    # tasks whose first Implement fails against the oracle and is reported `done --blocked`
    blocked_once: set[str] = field(default_factory=set)
    # an already-met oracle: the product holds the flags before Declare
    already_met: bool = False


class Driver:
    def __init__(self, root: Path, plan: Plan) -> None:
        self.root = root
        self.plan = plan
        self.change = root / "docs" / "changes" / plan.change
        self.commands: list[list[str]] = []
        self.done_exits: list[int] = []
        self.done_calls = 0
        self.verify_passes = 0
        self.spec_passes = 0
        self.blocked_done: set[str] = set()
        self.answered: dict[str, int] = {}
        self.halts: list[dict[str, Any]] = []
        self.core_runs = 0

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

    def oracle(self, task: Task) -> str:
        rel = f"tests/test_{task.tid.lower().replace('-', '_')}.py"
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file():
            path.write_text(
                "from pathlib import Path\n\n\ndef test_flag():\n"
                f"    assert {task.flag!r} in Path('src/calc.py').read_text(encoding='utf-8'), "
                f"'{task.tid} not implemented'\n",
                encoding="utf-8",
            )
        return rel

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        calc = self.root / "src" / "calc.py"
        text = calc.read_text(encoding="utf-8")
        line = task.flag if correctly else task.flag.replace("True", "False")
        if line not in text:
            calc.write_text(text + line + "\n", encoding="utf-8")

    def task_of(self, tid: str | None) -> Task:
        return next(t for t in self.plan.tasks if t.tid == tid)

    def act(self, data: dict[str, Any]) -> list[str]:
        """The Worker's work for the requirement `next` names; returns extra `done` arguments."""
        req = data.get("requirement") or {}
        rid, unit = req.get("id"), req.get("unit")
        if rid == "intake.request":
            request = self.change / "request.md"
            request.write_text(
                request.read_text(encoding="utf-8")
                + "\nCalculator operations.\n\n## Provenance\n\nTest.\n\n## Claims\n\n"
                + "".join(f"- CR-00{i} (expectation): {t.tid} works.\n" for i, t in enumerate(self.plan.tasks, 1)),
                encoding="utf-8",
            )
        elif rid == "analyzed.routing":
            claims = {
                f"CR-00{i}": {"summary": f"{t.tid}", "primary_capability": "system.core", "related_capabilities": [],
                              "policies": [], "confidence": "high"}
                for i, t in enumerate(self.plan.tasks, 1)
            }
            self.write("routing", {"identity": "routing", "fields": {"route": "code", "claims": claims}})
            self.write("slice", {"identity": "SLICE-01", "fields": {
                "title": "Calculator", "primary_capability": "system.core", "claims": sorted(claims),
                "spec_refs": ["docs/spec/core.md"]}, "body": "The calculator's operations."})
        elif rid == "specified.slice":
            self.spec_passes += 1
            spec = self.root / "docs" / "spec" / "core.md"
            anchor = f"REQ-0{1 + self.spec_passes}"
            spec.write_text(spec.read_text(encoding="utf-8")
                            + f"\n## {anchor}\n\nTHE SYSTEM SHALL calculate (pass {self.spec_passes}).\n",
                            encoding="utf-8")
            self.write("spec-delta", {"identity": "spec-delta", "fields": {
                "slices": ["SLICE-01"], "added": [f"docs/spec/core.md#{anchor}"], "modified": [], "removed": []},
                "body": f"## SLICE-01\n\nAdds {anchor}."})
        elif rid == "decomposed.tasks":
            ref = "docs/spec/core.md#REQ-02" if self.plan.spec_change else "docs/spec/core.md#REQ-01"
            for task in self.plan.tasks:
                tests = f"tests/test_{task.tid.lower().replace('-', '_')}.py"
                self.write("task", {"identity": task.tid, "fields": {
                    "slice": "SLICE-01", "title": f"Do {task.tid}", "kind": "feature",
                    "depends_on": task.depends_on, "requirement_delta": task.delta, "spec_refs": [ref],
                    "design_ref": None, "allowed_paths": ["src/calc.py", tests], "forbidden_paths": []},
                    "body": f"{task.tid}. Oracle: {tests}."})
        elif rid == "declared.red":
            task = self.task_of(unit)
            self.oracle(task)
            self.evidence("red", task.tid)
        elif rid == "implemented.green":
            task = self.task_of(unit)
            if task.tid in self.plan.blocked_once and task.tid not in self.blocked_done:
                self.implement(task, correctly=False)
                self.evidence("green", task.tid, expect_ok=False)
                self.blocked_done.add(task.tid)
                return ["--blocked", f"{task.tid}: the declared oracle cannot pass"]
            self.implement(task)
            self.evidence("green", task.tid)
        elif rid == "converged.outcome":
            outcomes = self.plan.outcomes
            outcome = outcomes[min(self.verify_passes, len(outcomes) - 1)]
            self.verify_passes += 1
            (self.change / "verification.md").write_text(
                f"# Change Verification\n\n- Outcome: `{outcome}`\n", encoding="utf-8")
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
        choice_id = picks[min(n, len(picks) - 1)]
        self.answered[key] = n + 1
        choice = next(c for c in halt["choices"] if c["id"] == choice_id)
        argv = shlex.split(choice["command"].replace("<", "").replace(">", ""))
        assert argv[0] == "deltafuse", argv
        code, out = self.cli(*argv[1:])
        assert code == 0, f"{choice['command']}: {out}"
        self.commit(f"human: {choice_id}")
        return True

    # --- the loop ----------------------------------------------------------------------------------

    def run(self, *, limit: int = 60) -> dict[str, Any]:
        code, out = self.cli("new", self.root, self.plan.change, "--intent", self.plan.intent)
        assert code == 0, out
        self.commit("new")
        for _ in range(limit):
            code, data = self.next()
            if data.get("halt"):
                if data["halt"]["kind"] == "done" or not self.answer(data):
                    return data
                continue
            assert code == 0, data
            extra = self.act(data)
            dcode, ddata = self.done(*extra)
            if not extra:
                # A refusal is planned only where the human answers next (a halt).
                assert dcode == 0 or ddata.get("halt") is not None, ddata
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
