"""Helper fixture builder for constructing mock DeltaFuse change packages programmatically."""

from __future__ import annotations
from pathlib import Path
from typing import Any
import yaml
from deltafuse.core.frontmatter import parse_frontmatter

# The capability the fixture product's catalogue holds; a slice is named by it (3.4 П10).
CAPABILITY = "system.core"
NLS = "\n"
# The test every code-route suite fixture reports as passed beside the Change's own tests.
REGRESSION_TEST = "tests.test_core::test_existing_behaviour"


def request_text(change_id: str, claims: dict[str, str], body: str = "# Request\n", *, kind: str = "expectation",
                 sources: list[str] | None = None) -> str:
    """request.md as the Writer writes it from Intake's typed claims (3.4 П10): claim id -> text."""
    meta: dict[str, Any] = {"change": change_id}
    if sources:
        meta["sources"] = list(sources)
    meta["claims"] = {cid: {"kind": kind, "text": text} for cid, text in claims.items()}
    return f"---\n{yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)}---\n\n{body}"


def red_test_id(task_id: str) -> str:
    """The test a fixture Red of *task_id* froze."""
    return f"tests.test_{task_id.lower()}::test_behaviour"


class MockChangeBuilder:
    def __init__(
        self,
        root_dir: Path,
        change_id: str = "CHG-001",
        title: str = "Mock Change",
        route: str = "code",
    ): 
        self.root_dir = root_dir
        self.change_id = change_id
        self.change_dir = root_dir / "docs" / "changes" / self.change_id
        self.change_dir.mkdir(parents=True, exist_ok=True)
        self.title = title
        self.route = route
        spec_dir = self.root_dir / "docs" / "spec"
        spec_dir.mkdir(parents=True, exist_ok=True)
        spec_core = spec_dir / "core.md"
        if not spec_core.exists():
            spec_core.write_text("# Core Spec\n## REQ-01\nCore requirement.\n", encoding="utf-8")
        if spec_core.is_file():
            self._ensure_core_capability()

    def _ensure_core_capability(self) -> None:
        catalog_path = self.root_dir / "docs" / "spec" / "_capabilities.yaml"
        data: dict[str, Any] = {"schema_version": 3, "domains": {}}
        if catalog_path.is_file():
            loaded = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        domains = data.setdefault("domains", {})
        if not isinstance(domains, dict):
            domains = {}
            data["domains"] = domains
        system = domains.setdefault("system", {})
        if not isinstance(system, dict):
            system = {}
            domains["system"] = system
        system.setdefault("summary", "Core system")
        caps = system.setdefault("capabilities", {})
        if not isinstance(caps, dict):
            caps = {}
            system["capabilities"] = caps
        caps.setdefault(
            "core",
            {
                "summary": "Core capability",
                "spec": ["docs/spec/core.md"],
            },
        )
        catalog_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def add_capability(self, capability: str, spec: list[str] | None = None) -> MockChangeBuilder:
        """A capability in the fixture catalogue (`domain.name`), when it is not there yet: a slice is named
        by its capability (3.4 П10), so two slices need two capabilities."""
        catalog_path = self.root_dir / "docs" / "spec" / "_capabilities.yaml"
        data = yaml.safe_load(catalog_path.read_text(encoding="utf-8")) if catalog_path.is_file() else None
        if not isinstance(data, dict):
            data = {"schema_version": 3, "domains": {}}
        domain, name = capability.split(".", 1)
        dobj = data.setdefault("domains", {}).setdefault(domain, {"summary": domain.capitalize()})
        caps = dobj.setdefault("capabilities", {})
        if name not in caps:
            caps[name] = {"summary": f"{name} capability", "spec": list(spec or ["docs/spec/core.md"])}
            catalog_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        return self

    def _baseline_revision(self) -> str:
        from deltafuse.core.manifest import base_revision

        return base_revision(self.root_dir, self.change_dir)

    def _update_change_yaml(self, updates: dict[str, Any]) -> None:
        cfile = self.change_dir / "change.yaml"
        if cfile.is_file():
            data = yaml.safe_load(cfile.read_text(encoding="utf-8"))
        else:
            data = {}
        data.update(updates)
        cfile.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def _write_evidence(self, dest: Path, payload: dict[str, Any]) -> None:
        from deltafuse.core.evidence import write_stamped_evidence

        write_stamped_evidence(dest, payload, self.root_dir)

    def _core_advance(self, gate: str) -> None:
        """Record a gate as `deltafuse done` does (3.4 П9): a `gate` record with the manifest tree,
        and at `declared` the copies of the tasks' product files. The fixture skips the requirements
        (its artifacts are minimal), never the order: the gate must be the Change's current one."""
        from deltafuse.core import gates, manifest
        from deltafuse.core.receipts import append
        from deltafuse.core.task_snapshot import declaring_paths, record_declaring_snapshot

        current = gates.fold(self.change_dir).current
        if current != gate:
            raise AssertionError(f"fixture bug: the Core records {current!r} next, not {gate!r}")
        self.vouch_written()  # the fixture's files, as the Writer would have recorded them
        act: dict[str, Any] = {"gate": gate, "held": [r.id for r in gates.TABLE[gate]]}
        copies: dict[str, str] = {}
        if gate == "decomposed":
            from deltafuse.core import writeset

            act["write_set"] = writeset.compute(self.change_dir)  # 3.4 П2: what the gate records
        if gate == "declared":
            copies = record_declaring_snapshot(self.root_dir, self.change_dir)
            act["copied"] = declaring_paths(self.change_dir)
        tree = manifest.record_tree(self.root_dir, self.change_dir, write_set=act.get("write_set"))
        append(self.change_dir, change=self.change_id, kind="gate", act=act, paths=copies, tree=tree)

    def _held(self, gate: str) -> bool:
        from deltafuse.core import gates

        return gates.fold(self.change_dir).held.get(gate) is not None

    def done_bit(self, step: str, unit: str | None = None) -> MockChangeBuilder:
        """The step's `done` record, as `deltafuse done` writes it."""
        record(self.change_dir, self.change_id, "done", {"step": step, "unit": unit})
        return self

    def step_intake(self, claims: list[str] | None = None, intent: str = "feature",
                    claim_kind: str = "expectation") -> MockChangeBuilder:
        if claims is None:
            claims = ["CR-001"]
        self.claims = list(claims)
        # 3.4 П10: the request kind's frontmatter, as the Writer writes it from Intake's typed claims. 3.4 П4:
        # an `expectation` with no specification change asks the human at Specify, a `constraint` does not.
        request = {"change": self.change_id, "claims": {
            c: {"kind": claim_kind, "text": f"Description for {c}"} for c in self.claims}}
        (self.change_dir / "request.md").write_text(
            f"---\n{yaml.safe_dump(request, sort_keys=False)}---\n\n# Request\n", encoding="utf-8")
        change_yaml = {
            "schema_version": 3,
            "id": self.change_id,
            "title": self.title,
            "intent": intent,
        }
        if self.route != "code":
            change_yaml["route"] = self.route
        (self.change_dir / "change.yaml").write_text(yaml.safe_dump(change_yaml, sort_keys=False), encoding="utf-8")
        self.vouch_written()
        return self

    def vouch_written(self) -> MockChangeBuilder:
        """A `write` record, as the Writer appends it, for every file of a Worker kind the fixture wrote since
        the last one (3.4 П10: `open.package` is "the bytes are the last record's")."""
        vouch_written(self.change_dir)
        return self

    def vouch(self, kind: str, *rels: str) -> MockChangeBuilder:
        """The `write` record the Writer appends for these files of the Change, as they are now."""
        from deltafuse.core import receipts

        paths = {receipts.rel_to(self.root_dir, self.change_dir / rel): receipts.file_digest(self.change_dir / rel)
                 for rel in rels}
        record(self.change_dir, self.change_id, "write",
               {"artifact": kind, "id": kind, "operation": "create", "fields": []}, paths)
        return self

    def set_sources(self, sources: list[str]) -> MockChangeBuilder:
        """The intake files request.md names in `sources` (3.4 П10: the request kind's field)."""
        request = self.change_dir / "request.md"
        meta, body = parse_frontmatter(request.read_text(encoding="utf-8"))
        meta = {"change": meta.get("change", self.change_id), "sources": list(sources),
                **{k: v for k, v in meta.items() if k not in ("change", "sources")}}
        request.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
        return self

    def step_analyze(self, slices: list[str] | None = None) -> MockChangeBuilder:
        """routing.yaml and one slice per primary capability (3.4 П10: a slice is named by its capability and
        groups the claims routed to it). With several capabilities the claims are dealt out in turn."""
        caps = list(slices or [CAPABILITY])
        for cap in caps:
            self.add_capability(cap)
        claims = list(getattr(self, "claims", ["CR-001"]))
        routing_claims = {cid: {"primary_capability": caps[n % len(caps)], "related_capabilities": []}
                          for n, cid in enumerate(claims)}
        (self.change_dir / "routing.yaml").write_text(
            yaml.safe_dump({"change": self.change_id, "claims": routing_claims}), encoding="utf-8")
        (self.change_dir / "analysis.md").write_text("# Analysis" + NLS + "Analysis summary.", encoding="utf-8")
        slices_dir = self.change_dir / "slices"
        slices_dir.mkdir(parents=True, exist_ok=True)
        for cap in caps:
            grouped = [cid for cid, row in routing_claims.items() if row["primary_capability"] == cap]
            meta = {"id": cap, "change": self.change_id, "claims": grouped, "spec_refs": ["docs/spec/core.md#REQ-01"]}
            (slices_dir / f"{cap}.md").write_text(
                "---" + NLS + yaml.safe_dump(meta, sort_keys=False) + "---" + NLS + NLS + f"# {cap}" + NLS + "Details" + NLS,
                encoding="utf-8")
        cov = {"change": self.change_id, "claims": {
            cid: {"slice": routing_claims[cid]["primary_capability"], "tasks": [],
                  "spec_refs": ["docs/spec/core.md#REQ-01"], "evidence": {}} for cid in claims}}
        (self.change_dir / "coverage.yaml").write_text(yaml.safe_dump(cov), encoding="utf-8")
        self.vouch_written()  # as the Writer records them (3.4 П10)
        # Intake closes before Analyze; a second analyze pass is not a second intake.
        if not self._held("intake"):
            self.done_bit("intake")
            self._core_advance("intake")
        return self

    def step_specify(self) -> MockChangeBuilder:
        # 3.4 П10: spec-delta.md is prose, one section per slice; the difference is the Core's.
        sections = "\n\n".join(f"## {f.stem}\n\nDetails" for f in sorted((self.change_dir / "slices").glob("*.md")))
        (self.change_dir / "spec-delta.md").write_text(f"---\nchange: {self.change_id}\n---\n\n{sections}\n",
                                                        encoding="utf-8")
        # The Core order: the analyzed gate, each slice's Specify done (3.4 П9), the Human Gate.
        self._core_advance("analyzed")
        self.specify_slices()
        from deltafuse.core.decide import DecideError, apply_decision

        try:
            apply_decision(self.change_dir, status="accepted", spec=True)
        except DecideError:
            pass  # the minimal fixture artifacts need not pass the real gate
        if not self._held("specified"):
            # The record still follows the order the Core enforces.
            self._core_advance("specified")
        return self

    def rework(self, step: str, text: str = "Reworked after the human's return.") -> MockChangeBuilder:
        """3.4 П5: after a return the Worker changes what the human returned (`<gate>.changed`) - a slice's prose
        (Analyze), spec-delta.md's prose (Specify) - as the Writer records it."""
        targets = {"analyze": sorted((self.change_dir / "slices").glob("*.md")),
                   "specify": [self.change_dir / "spec-delta.md"]}[step]
        for path in targets:
            path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + f"\n\n{text}\n", encoding="utf-8")
        return self.vouch_written()

    def specify_slices(self) -> MockChangeBuilder:
        """Each slice's Specify done (the bits `specified.slice` asks for)."""
        self.vouch_written()
        for slice_file in sorted((self.change_dir / "slices").glob("*.md")):
            self.done_bit("specify", slice_file.stem)
        return self

    def step_decompose(self, tasks: list[dict[str, Any]] | None = None) -> MockChangeBuilder:
        if tasks is None:
            tasks = [{
                "id": "TASK-001",
                "slice": CAPABILITY,
                "depends_on": [],
            }]
        tasks_dir = self.change_dir / "tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True)
        task_ids = []
        for t in tasks:
            tid = t["id"]
            task_ids.append(tid)
            slice_id = t.get("slice", CAPABILITY)
            deps = t.get("depends_on", [])
            deps_str = str(deps).replace("'", "")
            if "allowed_paths" in t:
                allowed = t["allowed_paths"]
            elif self.route == "docs":
                allowed = ["docs/spec/core.md"]
            elif self.route == "ops":
                allowed = ["docs/ops/runbook.md"]
            else:
                allowed = ["src/core.py"]
            allowed_str = "[" + ", ".join(allowed) + "]"
            task_md = (
                f"---\n"
                f"id: {tid}\n"
                f"change: {self.change_id}\n"
                f"slice: {slice_id}\n"
                f"title: Implement {tid}\n"
                f"depends_on: {deps_str}\n"
                f"requirement_delta: changes\n"
                f"spec_refs: [docs/spec/core.md#REQ-01]\n"
                f"allowed_paths: {allowed_str}\n"
                f"---\n\n# {tid}\nImplementation details\n"
            )
            (tasks_dir / f"{tid}.md").write_text(task_md, encoding="utf-8")

        # Update coverage with tasks
        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            if "claims" in cov and "CR-001" in cov["claims"]:
                cov["claims"]["CR-001"]["tasks"] = task_ids
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        self.vouch_written()  # as the Writer records them (3.4 П10)

        # Walk the gates the Core records on the way: analyzed first if Analyze is still open, then
        # specified (3.4 П4: a step of every Change) and Decompose.
        if not self._held("analyzed"):
            self._core_advance("analyzed")
        if not self._held("specified"):
            self._core_advance("specified")
        self.done_bit("decompose")
        self._core_advance("decomposed")
        return self

    def task_status(self, task_id: str = "TASK-001") -> str:
        """The task's state as the Core computes it (3.4 П9): pending, declared, implemented, blocked,
        cancelled or superseded - never the frontmatter field."""
        from deltafuse.core.gates import Ctx

        return Ctx(self.change_dir).task_state(task_id)

    def close_task(self, task_id: str, status: str) -> MockChangeBuilder:
        """Close a task as the Core reads it (3.4 П9): `cancelled` by the human's `decide --task`
        verdict, `superseded` by the fact - an already-green Red on a task that changes no
        requirement. No status is written."""
        task_file = self.change_dir / "tasks" / f"{task_id}.md"
        if status == "superseded":
            meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
            meta["requirement_delta"] = "none"
            task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
            self.vouch_written()
            write_v4(self.change_dir, "red", task_id, {
                "result": "already-green", "red": "already-green", "summary": "The oracle passes on unchanged code",
                "changed_paths": [f"tests/test_{task_id.lower()}.py"],
                "test_files": [f"tests/test_{task_id.lower()}.py"],
                "tests": {"source": "pytest", "failed": [], "passed": [red_test_id(task_id)], "not_run": [],
                          "skipped": [], "cases": [{"id": red_test_id(task_id), "red": "passed"}]},
            })
        elif status == "cancelled":
            record(self.change_dir, self.change_id, "decide",
                   {"subject": f"task:{task_id}", "decision": "cancelled", "note": "n"}, by="human")
        else:
            raise AssertionError(f"fixture bug: a task is closed as cancelled or superseded, not {status!r}")
        return self

    def step_through_decompose(self) -> MockChangeBuilder:
        """Intake, Analyze, Specify and Decompose with their defaults: where most gate tests start."""
        return self.step_intake().step_analyze().step_specify().step_decompose()

    def step_declare(self, task_id: str = "TASK-001") -> MockChangeBuilder:
        """An authentic schema-4 Red as `deltafuse evidence --phase red` writes it (3.4 П3): the task's test
        written since `decomposed`, failing on an assertion; for docs/ops its check file, failing."""
        if self.route in ("docs", "ops"):
            check = self.change_dir / "checks" / f"{task_id}.py"
            check.parent.mkdir(parents=True, exist_ok=True)
            target = "docs/spec/core.md" if self.route == "docs" else "docs/ops/runbook.md"
            if not check.is_file():
                check.write_text("from pathlib import Path\n"
                                 f"raise SystemExit(0 if Path({target!r}).is_file() else 1)\n", encoding="utf-8")
            rel = check.relative_to(self.root_dir).as_posix()
            write_v4(self.change_dir, "red", task_id, {
                "exit_code": 1, "result": "expected-failure", "red": "authentic",
                "summary": f"the check {rel} exited 1", "changed_paths": [target], "test_files": [rel],
            })
        else:
            test = self.root_dir / "tests" / f"test_{task_id.lower()}.py"
            if not test.is_file():
                test.parent.mkdir(parents=True, exist_ok=True)
                test.write_text("def test_behaviour():\n    assert False, 'not implemented'\n", encoding="utf-8")
            rel = test.relative_to(self.root_dir).as_posix()
            write_v4(self.change_dir, "red", task_id, {
                "exit_code": 1, "result": "expected-failure", "red": "authentic", "summary": "Test failed as expected",
                "changed_paths": [rel], "test_files": [rel],
                "tests": {"source": "pytest", "failed": [red_test_id(task_id)], "passed": [], "not_run": [],
                          "skipped": [], "cases": [{"id": red_test_id(task_id), "red": "assertion",
                                                    "type": "AssertionError"}]},
            })

        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            if "claims" in cov and "CR-001" in cov["claims"]:
                cov["claims"]["CR-001"]["evidence"]["red"] = f"evidence/red/{task_id}.yaml"
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        # The Red record is the declaration (3.4 П9): no status is written, and the Change stays
        # where it is until `declared` is recorded.
        return self

    def step_implement(self, task_id: str = "TASK-001") -> MockChangeBuilder:
        """An authentic schema-4 Green (3.4 П3): the task's product file changed since its Red, the frozen test
        passed in the Core's own run; then the whole suite on the new tree (`implemented.suite`)."""
        if self.route in ("docs", "ops"):
            target = self.root_dir / ("docs/spec/core.md" if self.route == "docs" else "docs/ops/runbook.md")
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                target.write_text("# Runbook\n", encoding="utf-8")
            write_v4(self.change_dir, "green", task_id, {
                "result": "passed", "summary": "the check exited 0",
                "changed_paths": [target.relative_to(self.root_dir).as_posix()],
                "test_files": [(self.change_dir / "checks" / f"{task_id}.py").relative_to(self.root_dir).as_posix()],
            })
        else:
            product = implement_product_file(self.root_dir, self.change_dir, task_id)
            write_v4(self.change_dir, "green", task_id, {
                "result": "passed", "summary": "Test passed after implementation",
                "changed_paths": [product], "test_files": [f"tests/test_{task_id.lower()}.py"],
                "product_changed": [product],
                "tests": {"source": "pytest", "failed": [], "passed": [red_test_id(task_id)], "not_run": [],
                          "skipped": [], "cases": [{"id": red_test_id(task_id), "red": "passed"}]},
            })
            record_suite(self.change_dir)

        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            if "claims" in cov and "CR-001" in cov["claims"]:
                cov["claims"]["CR-001"]["evidence"]["green"] = f"evidence/green/{task_id}.yaml"
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        # The Core records declared (Red accepted) and implemented (Green accepted).
        if not self._held("declared"):
            self._core_advance("declared")
        self._core_advance("implemented")
        return self

    def step_verify(self) -> MockChangeBuilder:
        (self.change_dir / "verification.md").write_text(
            "# Change Verification\n\n- Outcome: `converged`\n\nAll claims verified.\n",
            encoding="utf-8",
        )
        if self.route == "code":
            record_suite(self.change_dir)  # the suite on the gate's tree (`converged.suite`); usually the same

        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        self._core_advance("converged")
        return self


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _command(product_root: Path, template: str) -> str:
    from deltafuse.core import test_runs

    templates = test_runs.load(product_root)
    if templates is None or not templates.runs_tests:
        return "python -m pytest"
    return " ".join(templates.suite if template == "suite" else templates.select)


def write_v4(change_dir: Path, phase: str, task: str | None, fields: dict[str, Any]) -> dict[str, Any]:
    """A schema-4 record as `deltafuse evidence` writes it (3.4 П3), with the manifests of the disk now
    (`tree`), stamped by the Core. A fixture writes what the Core would have recorded."""
    from deltafuse.core import manifest, test_runs
    from deltafuse.core.evidence import write_stamped_evidence
    from deltafuse.core.fsm import find_repo_root

    change_dir = Path(change_dir)
    root = find_repo_root(change_dir)
    change_id = yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8"))["id"]
    payload: dict[str, Any] = {
        "schema_version": 4, "change": change_id, "task": task, "phase": phase, "timestamp": _now(),
        "command": _command(root, "suite" if phase == "suite" else "select"), "exit_code": 0, "summary": "",
        "spec_status": "unchanged", **fields,
    }
    payload["tree"] = manifest.record_tree(root, change_dir, sections=manifest.EVIDENCE_SECTIONS)
    if phase in ("red", "green"):
        from deltafuse.core import receipts

        rows = receipts.records(change_dir)
        payload.setdefault("after", str(rows[-1].get("digest") or "") if rows else "")
    if phase in ("green", "suite"):
        payload["base_revision"] = manifest.base_revision_of(payload["tree"])
    if phase == "suite":
        templates = test_runs.load(root)
        payload.setdefault("tests_digest", templates.digest if templates is not None else "")
        dest = test_runs.suite_path(change_dir, payload["tree"]["code"])
    else:
        dest = change_dir / "evidence" / phase / f"{task}.yaml"
    return write_stamped_evidence(dest, payload, root)


def record_suite(change_dir: Path, *, role: str = "run", failing: dict[str, str] | None = None) -> dict[str, Any]:
    """The whole suite on the current tree as `done` records it: every frozen Red test of the Change and
    REGRESSION_TEST passed, and *failing* (test id -> its `red` word) did not."""
    change_dir = Path(change_dir)
    passed = {REGRESSION_TEST}
    for red in sorted((change_dir / "evidence" / "red").glob("*.yaml")):
        data = yaml.safe_load(red.read_text(encoding="utf-8")) or {}
        tests = data.get("tests") or {}
        passed.update(str(t) for t in (tests.get("failed") or []) + (tests.get("passed") or []))
    failing = dict(failing or {})
    passed -= set(failing)
    return write_v4(change_dir, "suite", None, {
        "role": role, "duration_s": 1.0, "timeout": 120, "result": "failed" if failing else "passed",
        "expected": [], "unexpected": sorted(failing), "summary": "the whole suite",
        "tests": {"source": "pytest", "passed": sorted(passed), "failed": sorted(failing), "not_run": [],
                  "skipped": [], "cases": [{"id": tid, "red": word} for tid, word in sorted(failing.items())]},
    })


def implement_product_file(product_root: Path, change_dir: Path, task_id: str) -> str:
    """Change a product file the task may write (its first concrete non-test allowed path, or a new file
    under its first directory glob), as Implement does: Green must change the product (B-5)."""
    from deltafuse.core.product_layout import product_layout

    meta, _ = parse_frontmatter((Path(change_dir) / "tasks" / f"{task_id}.md").read_text(encoding="utf-8"))
    layout = product_layout(product_root)
    allowed = [str(p) for p in (meta or {}).get("allowed_paths") or [] if isinstance(p, str)]
    rel = next((p for p in allowed if not any(c in p for c in "*?[") and not layout.is_test(p)), None)
    if rel is None:
        globbed = next((p for p in allowed if p.endswith(("/**", "/*")) and not layout.is_test(p)), "src/**")
        rel = globbed.rsplit("/", 1)[0] + f"/{task_id.lower().replace('-', '_')}_impl.py"
    path = Path(product_root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    path.write_text(before + f"# {task_id} implemented\n", encoding="utf-8")
    return rel


def raise_issue(change_dir: Path, note: str = "the declared oracle cannot pass", *,
                task: str | None = "TASK-001") -> tuple[dict[str, Any], int]:
    """The Worker's `deltafuse issue` (3.4 П5), answered as `done` answers: (the next answer, exit code) - with
    `recorded: ["issue <task>"]` on success, the refusal in `errors` (exit 1) otherwise."""
    from deltafuse.core.protocol import Refused, issue, next_payload

    try:
        issue(change_dir, task=task, note=note)
    except Refused as ex:
        data, _ = next_payload(change_dir)
        data["recorded"] = []
        data["errors"] = [str(ex), *(data.get("errors") or [])]
        return data, 1
    data, _ = next_payload(change_dir)
    data["recorded"] = [f"issue {task or 'step'}"]
    return data, 0


def record_red(change_dir: Path, task_id: str = "TASK-001", *, freeze: bool = False) -> Path:
    """An authentic Red the Core recorded for a code-route task: what declares it (3.4 П9, П3 schema 4); *freeze*:
    with the oracle frozen per test, as the Core records it (`red_oracle_tests`)."""
    from deltafuse.core.fsm import find_repo_root

    change_dir = Path(change_dir)
    root = find_repo_root(change_dir)
    test = root / "tests" / f"test_{task_id.lower()}.py"
    if not test.is_file():
        test.parent.mkdir(parents=True, exist_ok=True)
        test.write_text("def test_behaviour():\n    assert False, 'not implemented'\n", encoding="utf-8")
    rel = test.relative_to(root).as_posix()
    write_v4(change_dir, "red", task_id, {
        "exit_code": 1, "result": "expected-failure", "red": "authentic", "summary": "Test failed as expected",
        "changed_paths": [rel], "test_files": [rel], **_frozen(root, rel, task_id, freeze),
        "tests": {"source": "pytest", "failed": [red_test_id(task_id)], "passed": [], "not_run": [], "skipped": [],
                  "cases": [{"id": red_test_id(task_id), "red": "assertion", "type": "AssertionError"}]},
    })
    return change_dir / "evidence" / "red" / f"{task_id}.yaml"


def _frozen(root: Path, rel: str, task_id: str, freeze: bool) -> dict[str, Any]:
    if not freeze:
        return {}
    from deltafuse.core.oracle import freeze_red_oracle

    frozen = freeze_red_oracle(root, [rel], [red_test_id(task_id)], test_files=[rel])
    return {"red_oracle_tests": frozen} if frozen else {}


def record_green_attempt(change_dir: Path, task_id: str = "TASK-001") -> Path:
    """A failed Green the Core recorded: what the Worker needs before it may block the task.

    A task with no Red record gets one first: a task is blocked on its declared oracle."""
    change_dir = Path(change_dir)
    if not (change_dir / "evidence" / "red" / f"{task_id}.yaml").is_file():
        record_red(change_dir, task_id)
    write_v4(change_dir, "green", task_id, {
        "exit_code": 1, "result": "failed", "summary": "the frozen Red test still fails", "changed_paths": [],
        "test_files": [f"tests/test_{task_id.lower()}.py"], "product_changed": [],
        "tests": {"source": "pytest", "failed": [red_test_id(task_id)], "passed": [], "not_run": [], "skipped": [],
                  "cases": [{"id": red_test_id(task_id), "red": "assertion", "type": "AssertionError"}]},
    })
    return change_dir / "evidence" / "green" / f"{task_id}.yaml"


def vouch_written(change_dir: Path) -> None:
    """The `write` records the Writer would have appended for the files of Worker kinds a test wrote by hand,
    as they are now (3.4 П10)."""
    import yaml as _yaml

    from deltafuse.core import receipts
    from deltafuse.core.fsm import find_repo_root, hand_edited

    change_dir = Path(change_dir)
    root = find_repo_root(change_dir)
    change_id = (_yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8")) or {})["id"]
    for tail, kind, _ in hand_edited(change_dir, root):
        record(change_dir, change_id, "write", {"artifact": kind, "id": kind, "operation": "create", "fields": []},
               {receipts.rel_to(root, change_dir / tail): receipts.file_digest(change_dir / tail)})


def flat_records(change_dir: Path) -> list[dict[str, Any]]:
    """The Change's records with `act` folded in, for asserting on (`gate`, `from`, `to`, ...)."""
    from deltafuse.core.receipts import records

    return [{**row, **(row.get("act") or {})} for row in records(change_dir)]


def record(
    change_dir: Path,
    change: str,
    kind: str,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
    tree: dict[str, str] | None = None,
    *,
    by: str = "worker",
    human_check: str = "none",
) -> dict[str, Any]:
    """Append one record to a Change's own journal as the Core does (core/receipts.py, 3.4 П1). The first
    `write` record of a Change holds the sections of the specification its difference is taken against, as
    `deltafuse new`'s does (3.4 П4)."""
    from deltafuse.core.receipts import append, records

    if kind == "write" and tree is None and not records(change_dir):
        from deltafuse.core.fsm import find_repo_root
        from deltafuse.core.spec_acceptance import ANCHORS, record_anchors

        tree = {ANCHORS: record_anchors(find_repo_root(Path(change_dir)), change_dir)}
    return append(change_dir, change=change, kind=kind, act=act, paths=paths, tree=tree, by=by,
                  human_check=human_check)
