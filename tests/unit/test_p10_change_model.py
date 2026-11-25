"""The audit's reproductions of 3.4 П10 (sections 1.3-1.6) as scenarios on a real product.

Each test states what the model of a Change makes true; until the step that makes it true it is
`xfail(strict=True)`, and that step lifts the mark:

* step 3 (references and the owner step at write) - a routing that names a claim the request does
  not have or a capability the catalogue does not, a slice that names an unknown claim, routing and
  slices written after `analyzed`, the `decomposed.ownership` refusal bypassed by a routing rewrite;
* step 4 (Writer = file + record) - A -> B -> A, and the refusal as the Worker sees it;
* step 6 (claims are Intake's typed input) - no phantom claims from a list in the prose.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.fixtures.lifecycle_driver import Driver, Plan, product

CHANGE = "CHG-001-p10"


def fresh(tmp_path: Path, name: str = "p", setup=None) -> Driver:
    root = tmp_path / name
    product(root)
    d = Driver(root, Plan(change=CHANGE))
    if setup is not None:
        setup(d)  # the product as the human has it before the Change is opened (3.4 П4: the base is `new`'s)
    code, out = d.cli("new", root, CHANGE, "--intent", "feature")
    assert code == 0, out
    d.commit("new")
    return d


def write(d: Driver, kind: str, envelope: dict[str, Any]) -> tuple[int, str]:
    """`artifact write` as the Worker runs it; the exit and the output, without asserting."""
    tmp = d.root / ".deltafuse" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    source = tmp / f"{kind}.json"
    source.write_text(json.dumps(envelope), encoding="utf-8")
    return d.cli("artifact", "write", "--kind", kind, "--change", d.change, "--input", source)


def intake(d: Driver, *claims: str) -> None:
    """Intake with these claims (one line of text each), closed by `done`."""
    code, out = write(d, "request", {"fields": {"claims": [{"kind": "expectation", "text": text} for text in claims]},
                                     "body": "The request."})
    assert code == 0, out
    code, data = d.done()
    assert code == 0 and "gate intake" in (data.get("recorded") or []), data


def routing(caps: dict[str, str]) -> dict[str, Any]:
    return {"identity": "routing", "fields": {"claims": {cid: {"primary_capability": cap} for cid, cap in caps.items()}}}


def a_slice(cap: str, refs: list[str]) -> dict[str, Any]:
    """A slice is named by its capability; its claims are the Core's (3.4 П10 step 7)."""
    return {"identity": cap, "fields": {"spec_refs": refs}, "body": "Scope."}


def analyze(d: Driver, caps: dict[str, str]) -> None:
    """Analyze: the routing, one slice per primary capability, `done` records `analyzed`."""
    code, out = write(d, "routing", routing(caps))
    assert code == 0, out
    for cap in sorted(set(caps.values())):
        code, out = write(d, "slice", a_slice(cap, [f"docs/spec/{cap.split('.', 1)[1]}.md"]))
        assert code == 0, out
    code, data = d.done()
    assert code == 0 and "gate analyzed" in (data.get("recorded") or []), data


def write_records(d: Driver) -> list[dict[str, Any]]:
    from deltafuse.core.receipts import records

    # The first is `deltafuse new`'s: it vouches for the change.yaml and request.md it scaffolds.
    return [row for row in records(d.change) if row.get("kind") == "write"][1:]


# --- 1.3: links nobody checks ---------------------------------------------------------------------


def test_a_routing_naming_a_claim_the_request_lacks_is_refused(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds", "never negative")
    code, out = write(d, "routing", routing({"CR-001": "system.core", "CR-002": "system.core",
                                             "CR-009": "system.core"}))
    assert code != 0 and "CR-009" in out, out
    assert not (d.change / "routing.yaml").exists()


def test_a_routing_naming_a_capability_the_catalogue_lacks_is_refused(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds", "never negative")
    code, out = write(d, "routing", routing({"CR-001": "nope.nothing", "CR-002": "system.core"}))
    assert code != 0 and "nope.nothing" in out and "system.core" in out, out  # the refusal names the valid ones


def test_a_routing_that_leaves_a_claim_unrouted_is_refused(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds", "never negative")
    code, out = write(d, "routing", routing({"CR-001": "system.core"}))
    assert code != 0 and "CR-002" in out, out


def test_a_slices_claims_are_the_routing_and_cannot_name_another(tmp_path: Path):
    """3.4 П10 step 7: a slice is the group of its capability's claims - the Core writes them; CR-777 (or
    any list from the Worker) is refused, and a slice of a capability no claim is routed to as well."""
    d = fresh(tmp_path)
    intake(d, "adds", "never negative")
    code, out = write(d, "routing", routing({"CR-001": "system.core", "CR-002": "system.core"}))
    assert code == 0, out
    code, out = write(d, "slice", {"identity": "system.core", "fields": {"claims": ["CR-001", "CR-777"]}})
    assert code != 0 and "/claims" in out, out
    code, out = write(d, "slice", a_slice("system.other", ["docs/spec/core.md"]))
    assert code != 0 and "system.other" in out, out
    code, out = write(d, "slice", a_slice("system.core", ["docs/spec/core.md"]))
    assert code == 0, out
    meta = yaml.safe_load((d.change / "slices" / "system.core.md").read_text(encoding="utf-8").split("---")[1])
    assert meta["claims"] == ["CR-001", "CR-002"], meta


def test_routing_and_slices_are_fixed_once_analyzed_is_recorded(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds")
    analyze(d, {"CR-001": "system.core"})
    before = (d.change / "routing.yaml").read_bytes()
    code, out = write(d, "routing", {"identity": "routing", "fields": {"claims": {
        "CR-001": {"primary_capability": "system.core", "related_capabilities": ["system.core"]}}}})
    assert code != 0 and "analyzed" in out and "deltafuse issue" in out, out  # names the Worker's way (3.4 П5)
    assert (d.change / "routing.yaml").read_bytes() == before
    code, out = write(d, "slice", {"identity": "system.core", "fields": {}, "body": "Another scope."})
    assert code != 0 and "analyzed" in out, out
    assert sorted(p.name for p in (d.change / "slices").iterdir()) == ["system.core.md"]


def _two_capabilities(d: Driver) -> None:
    catalog = d.root / "docs" / "spec" / "_capabilities.yaml"
    catalog.write_text(yaml.safe_dump({"schema_version": 3, "domains": {"system": {"summary": "s", "capabilities": {
        "core": {"summary": "core", "spec": ["docs/spec/core.md"], "code_roots": ["src/core"]},
        "other": {"summary": "other", "spec": ["docs/spec/other.md"], "code_roots": ["src/other"]}}}}},
        sort_keys=False), encoding="utf-8")
    (d.root / "docs" / "spec" / "other.md").write_text("# Other\n\n## OTH-01\n\nOther.\n", encoding="utf-8")
    for rel in ("src/other/x.py", "src/core/c.py"):
        (d.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (d.root / rel).write_text("X = 1\n", encoding="utf-8")
    d.commit("catalog")


def test_the_ownership_refusal_is_not_bypassed_by_a_routing_rewrite(tmp_path: Path):
    d = fresh(tmp_path, setup=_two_capabilities)
    intake(d, "adds", "also")
    analyze(d, {"CR-001": "system.core", "CR-002": "system.core"})
    spec = d.root / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nTHE SYSTEM SHALL add.\n", encoding="utf-8")
    code, out = write(d, "spec-delta", {"identity": "system.core", "body": "Adds REQ-02."})
    assert code == 0, out
    code, data = d.done()
    assert code in (0, 1), data
    code, out = d.cli("decide", d.change, "--spec", "--status", "accepted")
    assert code == 0, out
    d.commit("accept")
    code, out = write(d, "task", {"identity": "TASK-001", "fields": {
        "slice": "system.core", "title": "t", "depends_on": [], "requirement_delta": "changes",
        "spec_refs": ["docs/spec/core.md#REQ-02"], "allowed_paths": ["src/other/x.py", "tests/test_t1.py"]}, "body": "t"})
    assert code == 0, out
    code, data = d.done()
    assert code == 1 and (data.get("requirement") or {}).get("id") == "decomposed.ownership", data
    code, out = write(d, "routing", routing({"CR-001": "system.core", "CR-002": "system.other"}))
    assert code != 0 and "analyzed" in out, out
    code, data = d.done()
    assert code == 1 and (data.get("requirement") or {}).get("id") == "decomposed.ownership", data


# --- 1.4: the Writer's transaction layer -----------------------------------------------------------


def test_a_then_b_then_a_is_three_writes(tmp_path: Path):
    d = fresh(tmp_path)
    for title in ("A", "B", "A"):
        code, out = write(d, "change", {"identity": "change", "fields": {"title": title}})
        assert code == 0, out
    assert [yaml.safe_load((d.change / "change.yaml").read_text(encoding="utf-8"))["title"]] == ["A"]
    rows = write_records(d)
    assert len(rows) == 3 and all(sorted(r["act"]) == ["artifact", "fields", "id", "operation"] for r in rows), rows
    code, out = write(d, "change", {"identity": "change", "fields": {"title": "A"}})
    assert code == 0 and len(write_records(d)) == 3, out  # the same write again: a no-op
    assert not (d.root / ".deltafuse" / "journal").exists()


# --- 1.5: claims are Intake's typed input ---------------------------------------------------------


def test_a_list_in_the_requests_prose_makes_no_claim(tmp_path: Path):
    d = fresh(tmp_path)
    code, out = write(d, "request", {"fields": {
        "sources": [],
        "claims": [{"kind": "expectation", "text": "A fee of 1% is charged."},
                   {"kind": "constraint", "text": "The fee is never negative."}]},
        "body": "Replaces CR-104 of the old tracker.\n\n## Constraints\n\n- H2 database is used in tests.\n"
                "- S3 bucket keeps receipts.\n- P1 incidents page the team.\n- Q3 release.\n"})
    assert code == 0, out
    meta = yaml.safe_load((d.change / "request.md").read_text(encoding="utf-8").split("---")[1])
    assert sorted(meta["claims"]) == ["CR-001", "CR-002"], meta
    code, data = d.done()
    assert code == 0 and "gate intake" in (data.get("recorded") or []), data
    code, out = write(d, "routing", routing({"CR-001": "system.core", "CR-002": "system.core"}))
    assert code == 0, out


# --- 1.6: the refusal the Worker sees -------------------------------------------------------------


def test_the_refusal_names_the_field_its_instruction_and_the_valid_values(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds")
    code, out = d.cli("artifact", "write", "--kind", "routing", "--change", d.change, "--input",
                      _input(d, {"fields": {"claims": [{"id": "CR-001", "capability": "system.core"}]}}), "--json")
    assert code == 1, out
    refusal = json.JSONDecoder().raw_decode(out[out.find("{"):])[0]
    assert refusal["ok"] is False and refusal["form"]["kind"] == "routing", refusal
    errors = refusal["form"]["errors"]
    assert any(e["path"] == "/claims" for e in errors), errors
    assert "^((" not in out  # no regular expression; the instruction and the valid claims instead
    assert "CR-001" in json.dumps(refusal["form"]), refusal


def _input(d: Driver, envelope: dict[str, Any]) -> Path:
    tmp = d.root / ".deltafuse" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    source = tmp / "input.json"
    source.write_text(json.dumps(envelope), encoding="utf-8")
    return source


# --- step 9: requirement_delta is none | changes, `changes` cites the Change's difference -------------


def test_a_task_that_changes_cites_a_requirement_the_change_adds(tmp_path: Path, repo_root: Path):
    """Owner's decision 3, O2 of the plan: a task `changes` only a requirement this Change adds or modifies;
    with no difference (a bugfix that leaves the specification) it is refused; `none` is always written."""
    from deltafuse.core.installer import install
    from deltafuse.core.writer import Refused, write_artifact
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-910", title="Delta").step_intake().step_analyze().step_specify()
    task = {"slice": "system.core", "title": "Fix", "depends_on": [], "spec_refs": ["docs/spec/core.md#REQ-01"],
            "allowed_paths": ["src/core.py"]}
    with pytest.raises(Refused, match="requirement_delta"):
        write_artifact(builder.change_dir, "task", identity="TASK-001", fields={**task, "requirement_delta": "changes"})
    write_artifact(builder.change_dir, "task", identity="TASK-001", fields={**task, "requirement_delta": "none"})
    # Step 8: the difference is the Core's - REQ-01's text changed since `new` recorded its sections.
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8").replace("Core requirement.", "Core requirement, now stricter."),
                    encoding="utf-8")
    write_artifact(builder.change_dir, "task", identity="TASK-002", fields={**task, "requirement_delta": "changes"})


# --- step 10: the form in `next --json` -------------------------------------------------------------


def test_next_hands_out_the_form_of_the_kind_the_requirement_writes(tmp_path: Path):
    d = fresh(tmp_path)
    code, data = d.next()
    assert data["requirement"]["id"] == "intake.request" and data["form"]["kind"] == "request", data
    assert "observation" in data["form"]["choices"]["kind"]
    intake(d, "adds", "never negative")
    code, data = d.next()
    form = data["form"]
    assert data["requirement"]["id"] == "analyzed.routing" and form["kind"] == "routing", data
    assert sorted(form["input"]["fields"]["claims"]) == ["CR-001", "CR-002"]
    assert "system.core" in form["choices"]["primary_capability"] and form["context"]["CR-001"] == "adds"
    code, out = d.cli("next", d.root)
    assert "form: routing - deltafuse next --json" in out and '"choices"' not in out  # JSON only (decision 8)


def test_the_lifecycle_driver_writes_from_the_form_and_names_no_field():
    """Step 10: the driver fills the form `next --json` hands out; no field of a Worker kind is named in its
    code (nor in the Maven kit's). `kind` is left out: it is also the form's and the halt's own key."""
    import ast

    from deltafuse.core.model import KINDS, ListOf, MapOf, Obj
    from tests.fixtures import lifecycle_driver, maven_kit

    names: set[str] = set()

    def collect(fields) -> None:
        for f in fields:
            if f.owner != "worker":
                continue
            names.add(f.name)
            for t in (f.type, f.input):
                t = t.value if isinstance(t, MapOf) else t
                t = t.item if isinstance(t, ListOf) else t
                if isinstance(t, Obj):
                    collect(t.fields)

    for spec in KINDS.values():
        collect(spec.fields)
    names.discard("kind")
    assert {"primary_capability", "requirement_delta", "allowed_paths", "spec_refs", "claims"} <= names
    for module in (lifecycle_driver, maven_kit):
        source = Path(module.__file__).read_text(encoding="utf-8")
        strings = {n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        assert not strings & names, (module.__name__, sorted(strings & names))
