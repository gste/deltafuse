"""HS-001: next --json halt is the host button contract."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from jsonschema.validators import validator_for

from deltafuse.cli import main
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder, record
from tests.unit.test_queue import _write_proposed_dec


def _specify_done(builder: MockChangeBuilder) -> None:
    """Every slice specified (its Specify `done`) and a spec delta written: what the human's verdict
    waits for."""
    (builder.change_dir / "spec-delta.md").write_text(
        f"---\nchange: {builder.change_id}\n"
        "---\n\n## system.core\n\nDetails\n",
        encoding="utf-8",
    )
    builder.vouch_written()  # as the Writer records it (3.4 П10)
    record(builder.change_dir, builder.change_id, "done", {"step": "specify", "unit": "system.core"})


def _halt_schema(repo_root: Path) -> dict:
    path = repo_root / "docs" / "contracts" / "halt.schema.yaml"
    schema = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(schema, dict)
    return schema


def _assert_valid_halt(halt: dict, repo_root: Path) -> None:
    schema = _halt_schema(repo_root)
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    errors = [err.message for err in validator_cls(schema).iter_errors(halt)]
    assert errors == [], errors
    assert any(row.get("id") == "inspect" and row.get("command") is None for row in halt["choices"])
    for row in halt["choices"]:
        cmd = row.get("command")
        if cmd is None:
            continue
        text = str(cmd)
        assert text.startswith(("deltafuse decide ", "deltafuse return "))  # 3.4 П5: the human's return
        assert "git push" not in text
        assert "git merge" not in text


def _next_json(product: Path, capsys) -> tuple[int, dict]:
    ret = main(["next", str(product), "--json"])
    out, _ = capsys.readouterr()
    return ret, json.loads(out)


def test_halt_schema_is_draft_2020(repo_root: Path):
    schema = _halt_schema(repo_root)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert "halt/v2" in schema["$id"]


def test_next_json_done_halt_matches_contract(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    halt = data["halt"]
    assert halt["kind"] == "done"
    _assert_valid_halt(halt, repo_root)
    assert all(row["command"] is None for row in halt["choices"])


def test_next_json_decision_halt_matches_contract(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-080", title="Halt dec").step_intake()
    _write_proposed_dec(tmp_path, "CHG-080", title="Pick a store")
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 1
    halt = data["halt"]
    assert halt["kind"] == "decision"
    _assert_valid_halt(halt, repo_root)
    assert data["write"] == [] and data["do"] == []
    assert any("deltafuse decide" in (row["command"] or "") and "--decision" in (row["command"] or "") for row in halt["choices"])


def test_next_json_spec_halt_matches_contract(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-081", title="Halt spec").step_intake().step_analyze()
    # specification-proposed is reached from analyzed (intake + analyzed receipts).
    builder._core_advance("analyzed")
    _specify_done(builder)
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 1
    assert data["requirement"] == {"id": "specified.verdict", "owner": "human", "unit": None}
    halt = data["halt"]
    assert halt["kind"] == "spec"
    _assert_valid_halt(halt, repo_root)
    assert data["write"] == [] and data["do"] == []
    assert any("--spec" in (row["command"] or "") for row in halt["choices"])


def test_next_json_blocked_halt_matches_contract(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-083", title="Halt blocked").step_through_decompose()
    # A task is blocked by the Worker's `done --blocked` record, not by a status in its file (3.4 П9).
    record(builder.change_dir, builder.change_id, "issue",
           {"step": "implement", "task": "TASK-001", "note": "the oracle cannot pass", "digest": "sha256:x"}, by="worker")
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 1
    assert data["requirement"]["id"] == "open.issues"
    halt = data["halt"]
    assert halt["kind"] == "blocked"
    _assert_valid_halt(halt, repo_root)
    # Contract v1 addition (3.4 П9): a blocked halt names the `decide` that answers it.
    commands = [row["command"] for row in halt["choices"] if row["command"]]
    assert any("--task TASK-001 --status cancelled" in c for c in commands)
    assert any("deltafuse return " in c and "--to declare --task TASK-001" in c for c in commands)


def test_halt_schema_rejects_push_and_inspect_command(repo_root: Path):
    schema = _halt_schema(repo_root)
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    push = {
        "kind": "decision",
        "prompt": "Stop",
        "choices": [{"id": "push", "label": "Push", "command": "git push"}],
    }
    inspect_run = {
        "kind": "blocked",
        "prompt": "Stop",
        "choices": [{"id": "inspect", "label": "Inspect", "command": "deltafuse decide . --spec --status accepted"}],
    }
    assert list(validator_cls(schema).iter_errors(push))
    assert list(validator_cls(schema).iter_errors(inspect_run))


def test_ready_step_has_null_halt(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-082", title="Ready").step_intake()
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    assert data["halt"] is None
    assert data["skill"] == "intake" and data["requirement"]["owner"] == "worker"


def test_installer_adapters_do_not_vendor_oracle(tmp_path: Path, repo_root: Path):
    # Pack isolation for the Worker sandbox is `test_init_does_not_copy_oracle`.
    # This locks the generated adapter snapshot: no oracle.yaml / hidden_suite.
    install(target_dir=tmp_path, framework_root=repo_root)
    names = [p.as_posix() for p in tmp_path.rglob("*") if p.is_file()]
    joined = "\n".join(names).lower()
    assert "oracle.yaml" not in joined
    assert "hidden_suite" not in joined
    for root in (".agents/skills", ".cursor/skills", ".gemini/skills"):
        skill_root = tmp_path / root
        if not skill_root.is_dir():
            continue
        for path in skill_root.rglob("*.md"):
            text = path.read_text(encoding="utf-8").lower()
            assert "oracle.yaml" not in text
            assert "hidden_suite" not in text


def _spec_halt_product(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-082", title="Halt human check").step_intake().step_analyze()
    builder._core_advance("analyzed")
    _specify_done(builder)
    return builder


def test_halt_without_a_password_offers_buttons(tmp_path: Path, repo_root: Path, capsys):
    """No Human Gate password: the click in the chat runs `decide`, so the halt says
    it is buttons and marks no choice as terminal-only."""
    _spec_halt_product(tmp_path, repo_root)
    ret, data = _next_json(tmp_path, capsys)
    halt = data["halt"]
    _assert_valid_halt(halt, repo_root)
    assert halt["human_check"] == "none"
    assert "terminal_required" not in halt
    assert not any(row.get("interactive_only") for row in halt["choices"])
    assert "buttons" in halt["prompt"]


def test_halt_with_a_password_says_to_run_decide_in_a_terminal(tmp_path: Path, repo_root: Path, capsys):
    """With a password `decide` refuses a non-terminal, so a button would fail:
    the halt says so, marks the choices, and the prompt names what the human types."""
    from deltafuse.core import gate_password

    _spec_halt_product(tmp_path, repo_root)
    gate_password.set_password(tmp_path, "correct horse battery")
    ret, data = _next_json(tmp_path, capsys)
    halt = data["halt"]
    _assert_valid_halt(halt, repo_root)
    assert halt["human_check"] == "password"
    assert halt["terminal_required"] is True
    runnable = [row for row in halt["choices"] if row["command"]]
    assert runnable and all(row["interactive_only"] is True for row in runnable)
    assert "terminal" in halt["prompt"] and "password" in halt["prompt"]
    assert "Do not run" in halt["prompt"]
    # the command a human types is in the prompt, ready to copy
    assert runnable[0]["command"] in halt["prompt"]


def test_decide_without_a_terminal_names_the_command_to_type(tmp_path: Path, repo_root: Path, capsys):
    from deltafuse.core import gate_password

    builder = _spec_halt_product(tmp_path, repo_root)
    gate_password.set_password(tmp_path, "correct horse battery")
    # the builder's own directory: docs/changes also holds a README, and which entry
    # iterdir() yields first depends on the filesystem (CI on Linux took the README)
    change = builder.change_dir
    code = main(["decide", str(change), "--spec", "--status", "accepted"])
    err = capsys.readouterr().err
    assert code == 1
    assert "interactive terminal" in err
    assert f"deltafuse decide {change} --spec --status accepted" in err


def test_the_halt_contract_is_v2_and_a_return_choice_validates(repo_root: Path):
    """Owner's decision 2026-11-26: since 3.4 a choice's `command` may be `deltafuse return …` - the contract is v2."""
    schema = _halt_schema(repo_root)
    assert schema["$id"].endswith("/halt/v2"), schema["$id"]
    halt = {"kind": "spec", "prompt": "Specification accept is a Human Gate.",
            "choices": [{"id": "accept-spec:CHG-20261126-fee-3f9a", "label": "Accept the specification",
                         "command": "deltafuse decide docs/changes/CHG-20261126-fee-3f9a --spec --status accepted"},
                        {"id": "return-specify", "label": "Return it to Specify",
                         "command": 'deltafuse return docs/changes/CHG-20261126-fee-3f9a --to specify --note "<why>"'},
                        {"id": "inspect", "label": "Stop and inspect", "command": None}]}
    _assert_valid_halt(halt, repo_root)
    halt["choices"][1]["command"] = "deltafuse merge docs/changes/CHG-20261126-fee-3f9a"
    validator_cls = validator_for(schema)
    assert list(validator_cls(schema).iter_errors(halt)), "a command other than decide or return is refused"
