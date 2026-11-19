"""Helper fixture builder for constructing mock DeltaFuse change packages programmatically."""

from __future__ import annotations
from pathlib import Path
from typing import Any
import yaml
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.manifest import base_revision

# The test every code-route regression and verification fixture reports as passed.
REGRESSION_TEST = "tests.test_core::test_existing_behaviour"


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

    def _baseline_revision(self) -> str:
        return base_revision(self.root_dir)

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
        """V3-FIX-009: simulate the Core applying a gate transition.

        Appends a genuine transition record to the Change's journal - with the manifest tree,
        and at `declaring` the copies of the tasks' product files - and moves change.yaml to the
        gate target, the way `deltafuse advance` does; test fixtures must not hand-edit
        receipted statuses.
        """
        from deltafuse.core.task_snapshot import declaring_paths, record_declaring_snapshot
        from deltafuse.core.transitions import (
            GATE_ALLOWED_FROM,
            GATE_TARGETS,
            INITIAL_STATUS,
            _gate_reachable,
            record_status_move,
        )

        cfile = self.change_dir / "change.yaml"
        data = yaml.safe_load(cfile.read_text(encoding="utf-8")) or {}
        # The fixture skips check_gate (its artifacts are minimal), never the
        # order: receipts the Core would refuse hid the dead ends q0 single runs
        # found on 2026-09-21.
        current, target = data.get("status"), GATE_TARGETS[gate]
        if current not in GATE_ALLOWED_FROM[gate] or (
            current != target and not _gate_reachable(current, target)
        ):
            raise AssertionError(
                f"fixture bug: the Core would refuse gate {gate!r} from status {current!r}"
            )
        act: dict[str, Any] = {"gate": gate}
        if current == INITIAL_STATUS:
            # What `advance` records when a Change leaves `normalized` (audit 2026-11, FL-1).
            act["intent"] = data.get("intent")
        copies: dict[str, str] = {}
        if gate == "declaring":
            copies = record_declaring_snapshot(self.root_dir, self.change_dir)
            act["copied"] = declaring_paths(self.change_dir)
        record_status_move(self.change_dir, kind="transition", status=target, act=act, paths=copies, data=data)

    def step_intake(self, claims: list[str] | None = None, intent: str = "feature") -> MockChangeBuilder:
        if claims is None:
            claims = ["CR-001"]
        self.claims = list(claims)
        claims_text = "\n".join(f"- {c}: Description for {c}" for c in self.claims)
        (self.change_dir / "request.md").write_text(f"# Request\n{claims_text}\n", encoding="utf-8")
        lock_file = self.root_dir / ".deltafuse" / "lock.yaml"
        fw_hash = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        if lock_file.is_file():
            try:
                ldata = yaml.safe_load(lock_file.read_text(encoding="utf-8"))
                fw_hash = ldata.get("framework", {}).get("content_hash", fw_hash)
            except Exception:
                pass

        change_yaml = {
            "schema_version": 3,
            "id": self.change_id,
            "title": self.title,
            "status": "normalized",
            "framework": {
                "version": "2.0.0",
                "content_hash": fw_hash,
            },
            "intent": intent,
            "risk": "low",
            "source": {"request": "request.md", "intake_refs": []},
            "deltas": [],
            "slices": [],
            "decisions": [],
            "tasks": [],
            "verification": None,
        }
        if self.route != "code":
            change_yaml["route"] = self.route
        (self.change_dir / "change.yaml").write_text(yaml.safe_dump(change_yaml, sort_keys=False), encoding="utf-8")
        return self

    def step_analyze(self, slices: list[str] | None = None) -> MockChangeBuilder:
        if slices is None:
            slices = ["SLICE-01"]
        claims = list(getattr(self, "claims", ["CR-001"]))
        routing_claims = {
            cid: {
                "summary": f"Claim {cid}",
                "primary_capability": "system.core",
                "related_capabilities": [],
                "policies": [],
                "confidence": "high",
            }
            for cid in claims
        }
        routing = {
            "change": self.change_id,
            "claims": routing_claims,
        }
        if self.route != "code":
            routing["route"] = self.route
        (self.change_dir / "routing.yaml").write_text(yaml.safe_dump(routing), encoding="utf-8")
        (self.change_dir / "analysis.md").write_text("# Analysis\nAnalysis summary.", encoding="utf-8")
        slices_dir = self.change_dir / "slices"
        slices_dir.mkdir(parents=True, exist_ok=True)
        slice_objs = []
        claims_yaml = "[" + ", ".join(claims) + "]"
        for sl in slices:
            slice_objs.append({
                "id": sl,
                "file": f"slices/{sl}.md",
                "status": "draft",
            })
            slice_md = (
                f"---\n"
                f"id: {sl}\n"
                f"change: {self.change_id}\n"
                f"title: Title for {sl}\n"
                f"status: draft\n"
                f"primary_capability: system.core\n"
                f"related_capabilities: []\n"
                f"policies: []\n"
                f"spec_refs: [docs/spec/core.md#REQ-01]\n"
                f"claims: {claims_yaml}\n"
                f"depends_on: []\n"
                f"context_budget: {{max_tokens: 16000, max_files: 20}}\n"
                f"---\n\n# {sl}\nDetails\n"
            )
            (slices_dir / f"{sl}.md").write_text(slice_md, encoding="utf-8")
        cov_claims = {
            cid: {
                "slice": "SLICE-01",
                "tasks": [],
                "spec_refs": ["docs/spec/core.md#REQ-01"],
                "evidence": {},
                "status": "pending",
            }
            for cid in claims
        }
        cov = {
            "change": self.change_id,
            "claims": cov_claims,
        }
        (self.change_dir / "coverage.yaml").write_text(yaml.safe_dump(cov), encoding="utf-8")
        self._update_change_yaml({
            "analysis": {"routing": "routing.yaml", "summary": "analysis.md"},
            "slices": slice_objs,
        })
        # Core owns the transition; the intake receipt leaves the Change
        # Worker-held in `analyzing`. A second analyze pass is not a second intake.
        status = (yaml.safe_load((self.change_dir / "change.yaml").read_text(encoding="utf-8")) or {}).get("status")
        if status == "normalized":
            self._core_advance("intake")
        return self

    def step_specify(self) -> MockChangeBuilder:
        spec_delta = (
            f"---\n"
            f"change: {self.change_id}\n"
            f"status: proposed\n"
            f"slices: [SLICE-01]\n"
            f"added: []\n"
            f"modified: []\n"
            f"removed: []\n"
            f"---\n\n# Spec Delta\nDetails\n"
        )
        (self.change_dir / "spec-delta.md").write_text(spec_delta, encoding="utf-8")
        # The Core order: the analyzed gate, each slice's Specify done (3.4 П9), the Human Gate.
        self._core_advance("analyzed")
        self.specify_slices()
        from deltafuse.core.decide import apply_decision

        result = apply_decision(self.change_dir, status="accepted", spec=True)
        if not result.get("ok"):
            # The minimal fixture artifacts need not pass the real gate; the
            # receipt still follows the order the Core enforces.
            self._core_advance("specified")
        return self

    def specify_slices(self) -> MockChangeBuilder:
        """Each slice's Specify done (3.4 П9: the `done {step: specify, unit: S}` bit; on the П1
        storage a slice `state` record) - what the human's acceptance waits for."""
        for slice_file in sorted((self.change_dir / "slices").glob("*.md")):
            record(self.change_dir, self.change_id, "state",
                   {"artifact": "slice", "id": slice_file.stem, "to": "specified"})
        return self

    def step_decompose(self, tasks: list[dict[str, Any]] | None = None) -> MockChangeBuilder:
        if tasks is None:
            tasks = [{
                "id": "TASK-001",
                "slice": "SLICE-01",
                "depends_on": [],
            }]
        tasks_dir = self.change_dir / "tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True)
        task_ids = []
        for t in tasks:
            tid = t["id"]
            task_ids.append(tid)
            slice_id = t.get("slice", "SLICE-01")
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
                f"kind: feature\n"
                f"status: pending\n"
                f"depends_on: {deps_str}\n"
                f"requirement_delta: added\n"
                f"spec_refs: [docs/spec/core.md#REQ-01]\n"
                f"design_ref: null\n"
                f"allowed_paths: {allowed_str}\n"
                f"forbidden_paths: [src/secret.py]\n"
                f"context_budget: {{max_tokens: 16000, max_files: 24}}\n"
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

        self._update_change_yaml({
            "tasks": task_ids,
        })
        # Walk the gates the Core would require on the way: analyzed first if
        # the Change is still analyzing, then specified - the bug path goes
        # analyzed -> specified with the spec unchanged; the transition table
        # has no analyzed -> decomposed.
        change = yaml.safe_load((self.change_dir / "change.yaml").read_text(encoding="utf-8")) or {}
        status = change.get("status")
        if status in {"normalized", "analyzing"}:
            self._core_advance("analyzed")
            status = "analyzed"
        if status == "analyzed" and change.get("intent") != "bugfix":
            self._core_advance("specified")
        self._core_advance("decomposed")
        return self

    def task_status(self, task_id: str = "TASK-001") -> str:
        """The task's state as the Core computes it (3.4 П9): pending, declared, implemented, blocked,
        cancelled or superseded - never the frontmatter field."""
        from deltafuse.core.gates import Ctx

        return Ctx(self.change_dir).task_state(task_id)

    def close_task(self, task_id: str, status: str) -> MockChangeBuilder:
        """Close a task as the Core records it (audit 2026-11, FL-3): `cancelled` with the
        human's `decide --task` verdict, `superseded` with the `deltafuse state` receipt over an
        already-green Red on a task that changes no requirement. The fixture skips the status
        table, never the record a gate asks for."""
        from deltafuse.core.receipts import content_digest

        task_file = self.change_dir / "tasks" / f"{task_id}.md"
        meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
        before = meta.get("status")
        meta["status"] = status
        if status == "superseded":
            meta["requirement_delta"] = "none"
            self._write_evidence(
                self.change_dir / "evidence" / "red" / f"{task_id}.yaml",
                {
                    "schema_version": 3,
                    "change": self.change_id,
                    "task": task_id,
                    "phase": "red",
                    "timestamp": "2026-09-05T12:00:00Z",
                    "command": f"pytest tests/test_{task_id.lower()}.py",
                    "exit_code": 0,
                    "result": "already-green",
                    "summary": "The oracle passes on unchanged code",
                    "changed_paths": [f"tests/test_{task_id.lower()}.py"],
                    "spec_status": "unchanged",
                },
            )
        task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
        if status == "cancelled":
            record(
                self.change_dir, self.change_id, "decide",
                {"verdict": "task", "status": "cancelled", "id": task_id, "task_from": before},
                {task_file.relative_to(self.root_dir).as_posix(): content_digest(task_file.read_bytes())},
                by="human",
            )
        else:
            record(
                self.change_dir, self.change_id, "state",
                {"artifact": "task", "id": task_id, "from": before, "to": status},
                {task_file.relative_to(self.root_dir).as_posix(): content_digest(task_file.read_bytes())},
            )
        return self

    def step_through_decompose(self) -> MockChangeBuilder:
        """Intake, Analyze, Specify and Decompose with their defaults: where most gate tests start."""
        return self.step_intake().step_analyze().step_specify().step_decompose()

    def step_declare(self, task_id: str = "TASK-001") -> MockChangeBuilder:
        red_dir = self.change_dir / "evidence" / "red"
        red_dir.mkdir(parents=True, exist_ok=True)
        if self.route == "docs":
            ev = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "red",
                "timestamp": "2026-09-05T12:00:00Z",
                "command": "python -c \"from pathlib import Path; raise SystemExit(0 if Path('docs/spec/core.md').is_file() else 1)\"",
                # 3.4 П9: a task that promises a delta over an already-green Red is the human's
                # contradiction (declared.contradiction); the docs task's Red fails until it is written.
                "exit_code": 1,
                "result": "expected-failure",
                "failure_category": "missing-artifact",
                "summary": "Spec section not written yet",
                "changed_paths": ["docs/spec/core.md"],
                "spec_status": "unchanged",
            }
        elif self.route == "ops":
            ev = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "red",
                "timestamp": "2026-09-05T12:00:00Z",
                "command": "python -c \"from pathlib import Path; raise SystemExit(0 if Path('docs/ops/runbook.md').is_file() else 1)\"",
                "exit_code": 1,
                "result": "expected-failure",
                "failure_category": "missing-artifact",
                "summary": "Ops file not yet written",
                "changed_paths": ["docs/ops/runbook.md"],
                "spec_status": "unchanged",
            }
        else:
            ev = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "red",
                "timestamp": "2026-09-05T12:00:00Z",
                "command": f"pytest tests/test_{task_id.lower()}.py",
                "exit_code": 1,
                "result": "expected-failure",
                "failure_category": "behavioral-mismatch",
                "summary": "Test failed as expected",
                "changed_paths": [f"tests/test_{task_id.lower()}.py"],
                "spec_status": "unchanged",
            }
        self._write_evidence(red_dir / f"{task_id}.yaml", ev)

        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            if "claims" in cov and "CR-001" in cov["claims"]:
                cov["claims"]["CR-001"]["evidence"]["red"] = f"evidence/red/{task_id}.yaml"
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        # The Worker declares the task (deltafuse state); the gate needs every
        # task declared with its own Red evidence.
        task_file = self.change_dir / "tasks" / f"{task_id}.md"
        if task_file.is_file():
            meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
            if meta.get("status") == "pending":
                meta["status"] = "declared"
                front = yaml.safe_dump(meta, sort_keys=False)
                task_file.write_text(f"---\n{front}---\n{body}", encoding="utf-8")

        # No Change status write: the Core never writes 'declaring' to a Change,
        # and a fixture that did hid the dead end at the declaring gate (q0 run
        # 20260921T111852Z). The Change stays 'decomposed' until advance.
        return self

    def step_implement(self, task_id: str = "TASK-001") -> MockChangeBuilder:
        green_dir = self.change_dir / "evidence" / "green"
        green_dir.mkdir(parents=True, exist_ok=True)
        if self.route == "docs":
            ev_green = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "green",
                "timestamp": "2026-09-05T12:10:00Z",
                "command": "python -c \"from pathlib import Path; raise SystemExit(0 if Path('docs/spec/core.md').is_file() else 1)\"",
                "exit_code": 0,
                "result": "passed",
                "summary": "Docs file oracle passed",
                "changed_paths": ["docs/spec/core.md"],
                "spec_status": "unchanged",
                "base_revision": self._baseline_revision(),
            }
            self._write_evidence(green_dir / f"{task_id}.yaml", ev_green)
            ev_reg = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "regression",
                "timestamp": "2026-09-05T12:15:00Z",
                "command": "python -c \"print('docs-route: no product pytest')\"",
                "exit_code": 0,
                "result": "passed",
                "summary": "No src regression for docs route",
                "changed_paths": ["docs/spec/core.md"],
                "spec_status": "unchanged",
                "base_revision": self._baseline_revision(),
            }
            reg_dir = self.change_dir / "evidence" / "regression"
            reg_dir.mkdir(parents=True, exist_ok=True)
            self._write_evidence(reg_dir / f"{task_id}.yaml", ev_reg)
        elif self.route == "ops":
            ev_green = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "green",
                "timestamp": "2026-09-05T12:10:00Z",
                "command": "python -c \"from pathlib import Path; raise SystemExit(0 if Path('docs/ops/runbook.md').is_file() else 1)\"",
                "exit_code": 0,
                "result": "passed",
                "summary": "Ops file oracle passed",
                "changed_paths": ["docs/ops/runbook.md"],
                "spec_status": "unchanged",
                "base_revision": self._baseline_revision(),
            }
            self._write_evidence(green_dir / f"{task_id}.yaml", ev_green)
            ev_reg = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "regression",
                "timestamp": "2026-09-05T12:15:00Z",
                "command": "python -c \"print('ops-route: no product pytest')\"",
                "exit_code": 0,
                "result": "passed",
                "summary": "No src regression for ops route",
                "changed_paths": ["docs/ops/runbook.md"],
                "spec_status": "unchanged",
                "base_revision": self._baseline_revision(),
            }
            reg_dir = self.change_dir / "evidence" / "regression"
            reg_dir.mkdir(parents=True, exist_ok=True)
            self._write_evidence(reg_dir / f"{task_id}.yaml", ev_reg)
        else:
            reg_dir = self.change_dir / "evidence" / "regression"
            reg_dir.mkdir(parents=True, exist_ok=True)
            ev_green = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "green",
                "timestamp": "2026-09-05T12:10:00Z",
                "command": f"pytest tests/test_{task_id.lower()}.py",
                "exit_code": 0,
                "result": "passed",
                "summary": "Test passed after implementation",
                # What the Core records: pytest's own report of the run (a passing
                # run with none is refused as one that ran no test).
                "tests": {"source": "junitxml", "passed": [f"tests.test_{task_id.lower()}::test_behaviour"]},
                "changed_paths": ["src/core.py"],
                "spec_status": "unchanged",
                "base_revision": self._baseline_revision(),
            }
            self._write_evidence(green_dir / f"{task_id}.yaml", ev_green)
            ev_reg = {
                "schema_version": 3,
                "change": self.change_id,
                "task": task_id,
                "phase": "regression",
                "timestamp": "2026-09-05T12:15:00Z",
                "command": "pytest tests/",
                "exit_code": 0,
                "result": "passed",
                "summary": "Full test suite passed",
                "tests": {"source": "junitxml", "passed": [REGRESSION_TEST]},
                "changed_paths": ["src/core.py"],
                "spec_status": "unchanged",
                "base_revision": self._baseline_revision(),
            }
            self._write_evidence(reg_dir / f"{task_id}.yaml", ev_reg)

        task_file = self.change_dir / "tasks" / f"{task_id}.md"
        if task_file.is_file():
            meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
            meta["status"] = "implemented"
            front = yaml.safe_dump(meta, sort_keys=False)
            task_file.write_text(f"---\n{front}---\n{body}", encoding="utf-8")

        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            if "claims" in cov and "CR-001" in cov["claims"]:
                cov["claims"]["CR-001"]["evidence"]["green"] = f"evidence/green/{task_id}.yaml"
                cov["claims"]["CR-001"]["evidence"]["regression"] = f"evidence/regression/{task_id}.yaml"
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        # Core records declaring (Red accepted) and implemented (Green accepted).
        self._core_advance("declaring")
        self._core_advance("implemented")
        return self

    def step_verify(self) -> MockChangeBuilder:
        (self.change_dir / "verification.md").write_text(
            "# Change Verification\n\n- Outcome: `converged`\n\nAll claims verified.\n",
            encoding="utf-8",
        )
        ver_dir = self.change_dir / "evidence" / "verification"
        ver_dir.mkdir(parents=True, exist_ok=True)
        ev_ver = {
            "schema_version": 3,
            "change": self.change_id,
            "phase": "verification",
            "timestamp": "2026-09-05T12:20:00Z",
            "command": (
                "pytest tests/"
                if self.route == "code"
                else "python -c \"print('verify: file and traceability oracle')\""
            ),
            "exit_code": 0,
            "result": "passed",
            "summary": "Verification pass passed",
            **({"tests": {"source": "junitxml", "passed": [REGRESSION_TEST]}} if self.route == "code" else {}),
            "changed_paths": [],
            "spec_status": "unchanged",
            "base_revision": self._baseline_revision(),
        }
        self._write_evidence(ver_dir / "run.yaml", ev_ver)

        tasks_dir = self.change_dir / "tasks"
        if tasks_dir.is_dir():
            for tf in tasks_dir.glob("*.md"):
                meta, body = parse_frontmatter(tf.read_text(encoding="utf-8"))
                meta["status"] = "verified"
                front = yaml.safe_dump(meta, sort_keys=False)
                tf.write_text(f"---\n{front}---\n{body}", encoding="utf-8")

        cov_file = self.change_dir / "coverage.yaml"
        if cov_file.is_file():
            cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
            if "claims" in cov and "CR-001" in cov["claims"]:
                cov["claims"]["CR-001"]["evidence"]["verification"] = "evidence/verification/run.yaml"
                cov["claims"]["CR-001"]["status"] = "verified"
            cov_file.write_text(yaml.safe_dump(cov), encoding="utf-8")

        self._core_advance("converged")
        return self


def record_red(change_dir: Path, task_id: str = "TASK-001") -> Path:
    """An authentic Red the Core recorded for a code-route task, the task's status untouched.

    `deltafuse state --task --status declared` needs it (audit 3, A-13): written through the Core's
    own stamp, as `deltafuse evidence --phase red` writes a behavioural failure.
    """
    from datetime import datetime, timezone

    from deltafuse.core.evidence import write_stamped_evidence
    from deltafuse.core.fsm import find_repo_root

    change_dir = Path(change_dir)
    change_id = yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8"))["id"]
    red = change_dir / "evidence" / "red" / f"{task_id}.yaml"
    write_stamped_evidence(
        red,
        {
            "schema_version": 3,
            "change": change_id,
            "task": task_id,
            "phase": "red",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "command": f"pytest tests/test_{task_id.lower()}.py",
            "exit_code": 1,
            "result": "expected-failure",
            "failure_category": "behavioral-mismatch",
            "summary": "Test failed as expected",
            "changed_paths": [f"tests/test_{task_id.lower()}.py"],
            "spec_status": "unchanged",
        },
        find_repo_root(change_dir),
    )
    return red


def record_green_attempt(change_dir: Path, task_id: str = "TASK-001") -> Path:
    """A failed Green the Core recorded: what the Worker needs before it may block the task.

    A task with no Red record gets one first: a task is blocked on its declared oracle.

    Written through the Core's own stamp (`write_stamped_evidence`), as `deltafuse evidence
    --phase green` writes it when the frozen Red tests still fail.
    """
    from datetime import datetime, timezone

    from deltafuse.core.evidence import write_stamped_evidence
    from deltafuse.core.fsm import find_repo_root

    change_dir = Path(change_dir)
    change_id = yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8"))["id"]
    product_root = find_repo_root(change_dir)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    red = change_dir / "evidence" / "red" / f"{task_id}.yaml"
    if not red.is_file():
        # A task is blocked on its declared oracle, so it has one.
        write_stamped_evidence(
            red,
            {
                "schema_version": 3,
                "change": change_id,
                "task": task_id,
                "phase": "red",
                "timestamp": now,
                "command": f"pytest tests/test_{task_id.lower()}.py",
                "exit_code": 1,
                "result": "expected-failure",
                "failure_category": "behavioral-mismatch",
                "summary": "Test failed as expected",
                "changed_paths": [f"tests/test_{task_id.lower()}.py"],
                "spec_status": "unchanged",
            },
            product_root,
        )
    dest = change_dir / "evidence" / "green" / f"{task_id}.yaml"
    write_stamped_evidence(
        dest,
        {
            "schema_version": 3,
            "change": change_id,
            "task": task_id,
            "phase": "green",
            "timestamp": now,
            "command": f"pytest tests/test_{task_id.lower()}.py",
            "exit_code": 1,
            "result": "failed",
            "failure_category": "behavioral-mismatch",
            "summary": "the frozen Red test still fails",
            "changed_paths": [],
            "spec_status": "unchanged",
            "base_revision": base_revision(product_root),
        },
        product_root,
    )
    return dest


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
    """Append one record to a Change's own journal as the Core does (core/receipts.py, 3.4 П1)."""
    from deltafuse.core.receipts import append

    return append(change_dir, change=change, kind=kind, act=act, paths=paths, tree=tree, by=by,
                  human_check=human_check)
