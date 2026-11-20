"""Run the product's tests as the Core builds them and write Change evidence YAML (kernel, no LLM)."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import shlex
import shutil
import subprocess

from typing import Any

import yaml

from deltafuse.core.context import load_change_route, posix_relpath
from deltafuse.core.fsm import (
    CONTRACT_GATES,
    _load_record,
    _validate_evidence_changed_paths_contract,
    find_repo_root,
    green_record_errors,
)
from deltafuse.core.oracle import freeze_red_oracle
from deltafuse.core.leash import git_dirty_paths, is_exempt_path, LeashError

RECORDED_BY = "deltafuse-evidence"
STAMP_KEYS = frozenset({"recorded_by", "recorded_sha256"})
class EvidenceRunError(Exception):
    """Usage or package error before a command is classified."""


@dataclass
class EvidenceOutcome:
    payload: dict[str, Any]
    dest: Path
    authentic: bool
    errors: list[str] = field(default_factory=list)


def _posix_paths(paths: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        rel = raw.replace("\\", "/").lstrip("/")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        out.append(rel)
    return out


def _load_change_id(change_path: Path) -> str:
    change_file = change_path / "change.yaml"
    if not change_file.is_file():
        raise EvidenceRunError(f"Missing required change.yaml in {change_path}")
    try:
        data = yaml.safe_load(change_file.read_text(encoding="utf-8"))
    except Exception as ex:
        raise EvidenceRunError(f"Failed to parse change.yaml: {ex}") from ex
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise EvidenceRunError("change.yaml must contain string id")
    return data["id"]


# Windows runs a `.cmd`/`.bat` runner through cmd.exe, which CreateProcess does not find by its
# bare name (Maven is `mvn.cmd`, Gradle `gradle.bat`/`gradlew.bat`).
BATCH_SUFFIXES = frozenset({".cmd", ".bat"})
# cmd.exe reads these in a batch file's arguments as its own (chaining, redirection, escapes,
# variables), so an argument holding one would run more than the test command.
CMD_METACHARACTERS = frozenset("&|<>^%")


def _on_windows() -> bool:
    return os.name == "nt"


def resolve_runner(argv: list[str], repo_root: Path) -> list[str]:
    """*argv* with a Windows batch runner replaced by the script it names.

    Fuse-Back on J01 (2026-10-08, Windows 11, Maven 3.9.12): `-- mvn -B test` ran nothing - Maven
    on Windows is `mvn.cmd`, CreateProcess does not find it by `mvn` - and Red was recorded
    `fixture-error` with `[WinError 2]`; writing `mvn.cmd` in the product breaks Linux and CI.
    Only a `.cmd`/`.bat` that `shutil.which` finds (PATHEXT) is substituted: anything else runs
    as given, because CreateProcess looks in the running interpreter's own directory first and a
    PATH lookup would swap the venv's `python` for another one. A runner with a path
    (`./gradlew`) is looked for in the product. Elsewhere than Windows the argv runs as given.
    """
    if not argv or not _on_windows():
        return list(argv)
    program = str(argv[0])
    target = program
    if "/" in program or "\\" in program:
        path = Path(program)
        target = str(path if path.is_absolute() else repo_root / path)
    found = shutil.which(target)
    if not found or Path(found).suffix.lower() not in BATCH_SUFFIXES:
        return list(argv)
    unsafe = [arg for arg in argv[1:] if CMD_METACHARACTERS & set(str(arg))]
    if unsafe:
        raise EvidenceRunError(
            f"'{program}' is the batch file {found}, which Windows runs through cmd.exe, and cmd.exe "
            f"reads & | < > ^ % in its arguments as its own: {', '.join(repr(a) for a in unsafe)}. "
            "Pass the test command without them; nothing was run or recorded"
        )
    return [found, *argv[1:]]


def decode_output(raw: object) -> str:
    """A child's output as text: UTF-8 when it is valid UTF-8, else the locale's encoding.

    Audit 2026-11-16 (df-evidence #14): on a Russian Windows a child writes its pipe in the ANSI
    code page (cp1251) and the Core decoded it as UTF-8 with `replace`, so a Cyrillic message in a
    record's summary was mojibake. Text in a legacy code page is almost never valid UTF-8, so
    trying UTF-8 first keeps runners that write UTF-8 (pytest under PYTHONUTF8, Maven with
    `-Dfile.encoding=UTF-8`) as they are.
    """
    if raw is None:
        return ""
    if not isinstance(raw, bytes):
        return str(raw)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    import locale

    try:
        return raw.decode(locale.getpreferredencoding(False) or "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


# After the timeout kills the run, how long the Core still waits for its output pipes to close.
_DRAIN_SECONDS = 15


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill *proc* and every process it started.

    Audit 2026-11-16 (df-evidence #9): `subprocess.run(timeout=...)` killed only the program it
    started. Maven on Windows is `mvn.cmd`, so that was cmd.exe; java, its child, held the output
    pipes open, a 10 s timeout took 49.6 s, and a hanging test hung `deltafuse evidence`.
    """
    try:
        if _on_windows():
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=_DRAIN_SECONDS,
            )
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _launch(
    argv: list[str], *, cwd: Path, timeout: int, env: dict[str, str] | None = None
) -> tuple[int, bytes, bytes, bool]:
    """Run a test command: (exit code, stdout, stderr, timed out). FileNotFoundError when the
    program does not exist. On timeout the whole process tree is killed (`_kill_tree`)."""
    popen_kwargs: dict[str, Any] = {}
    if not _on_windows():
        popen_kwargs["start_new_session"] = True  # its own process group, killed as one
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        **popen_kwargs,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
        return int(proc.returncode), out or b"", err or b"", False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=_DRAIN_SECONDS)
        except subprocess.TimeoutExpired:
            out, err = b"", b""  # a grandchild outlived the kill and still holds the pipes
        return 124, out or b"", err or b"", True


def _contract_errors_now(change_path: Path, phase: str, dest: Path, route: str) -> list[str]:
    """The gate's changed_paths check on this record, now rather than at the gate.

    Fuse-Back shopkit (2026-10-08): evidence said "authentic" and the `declared` gate refused the
    record a step later, when it could no longer be retaken.
    """
    if phase not in CONTRACT_GATES:
        return []
    contract = CONTRACT_GATES[phase][0]
    # Selected by file, not by the message text: the forbidden_paths and docs/ops messages name
    # the record without a colon after it, and a text filter dropped both at record time.
    return [
        msg + (
            " - the specification changed after the `specified` gate accepted it, and "
            f"{contract.capitalize()} does not write the specification"
            if "'docs/spec/" in msg else ""
        )
        for msg in _validate_evidence_changed_paths_contract(
            change_path, phase, route=route, only_file=dest.name
        )
    ]


def _sanitize_command(argv: list[str]) -> str:
    try:
        return shlex.join(argv)
    except Exception:
        return " ".join(argv)


def _red_failed_tests(change_path: Path, task: str | None) -> list[str]:
    """The tests the Red record of this task says failed."""
    if not task:
        return []
    tests = _load_record(change_path / "evidence" / "red" / f"{task}.yaml").get("tests")
    failed = tests.get("failed") if isinstance(tests, dict) else None
    return [str(name) for name in failed or [] if str(name).strip()]


def _lock_pin(product_root: Path) -> str:
    lock = Path(product_root) / ".deltafuse" / "lock.yaml"
    if not lock.is_file():
        return ""
    try:
        data = yaml.safe_load(lock.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    framework = data.get("framework")
    if not isinstance(framework, dict):
        return ""
    pin = framework.get("content_hash")
    return pin if isinstance(pin, str) else ""


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, Path):
        return str(value).replace("\\", "/")
    return value


def stamp_digest(payload: dict[str, Any], product_root: Path) -> str:
    body = {key: payload[key] for key in payload if key not in STAMP_KEYS}
    material = {"pin": _lock_pin(product_root), "evidence": _jsonable(body)}
    raw = json.dumps(material, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _as_yaml_reads_it(payload: dict[str, Any]) -> dict[str, Any]:
    """*payload* as a reader of the written record gets it back.

    Audit 2026-11-17 (FE-14): the stamp was computed over the payload in memory, and YAML does
    not return every string as written - U+0085 (NEL) in a runner's output is a line break to it -
    so the Core refused a record it had just stamped. The stamp is taken over the round-tripped
    payload, whatever field the character is in and however the record is dumped afterwards.
    """
    current = payload
    for _ in range(3):  # one pass settles it; a second confirms
        try:
            back = yaml.safe_load(yaml.safe_dump(current, sort_keys=False, allow_unicode=True))
        except yaml.YAMLError:
            return current
        if not isinstance(back, dict) or back == current:
            return current
        current = back
    return current


def stamp_evidence(payload: dict[str, Any], product_root: Path) -> dict[str, Any]:
    """Return a copy of *payload* with the kernel evidence stamp."""
    out = _as_yaml_reads_it({key: value for key, value in payload.items() if key not in STAMP_KEYS})
    out["recorded_by"] = RECORDED_BY
    out["recorded_sha256"] = stamp_digest(out, product_root)
    return out


def evidence_stamp_error(payload: dict[str, Any], product_root: Path) -> str | None:
    """None when the kernel stamp matches the payload."""
    if not isinstance(payload, dict):
        return "evidence is not a mapping"
    if payload.get("recorded_by") != RECORDED_BY:
        return "evidence is not stamped by deltafuse evidence"
    want = stamp_digest(payload, product_root)
    if payload.get("recorded_sha256") != want:
        return "evidence stamp does not match the recorded payload"
    return None


def write_stamped_evidence(
    path: Path,
    payload: dict[str, Any],
    product_root: Path,
    lock_timeout: float = 5.0,
    *,
    held: bool = False,
) -> dict[str, Any]:
    """Stamp *payload* and write YAML under ProductMutationLock using atomic storage (*held*: the caller
    holds it already - `done` running the suite)."""
    from deltafuse.core.artifact_registry import ArtifactRegistry
    from deltafuse.core.artifact_lock import ProductMutationLock
    from deltafuse.core.artifact_storage import atomic_create, atomic_replace

    registry = ArtifactRegistry()
    val_res = registry.validate_storage_schema("evidence", payload)
    if not val_res.valid:
        diag_msgs = [f"{d.path}: {d.message}" for d in val_res.diagnostics]
        raise EvidenceRunError(f"Evidence storage schema validation failed: {'; '.join(diag_msgs)}")

    stamped = stamp_evidence(payload, product_root)
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    yaml_bytes = yaml.safe_dump(stamped, sort_keys=False, allow_unicode=True).encode("utf-8")

    with contextlib.nullcontext() if held else ProductMutationLock(product_root, timeout=lock_timeout):
        if dest.is_file():
            atomic_replace(dest, yaml_bytes)
        else:
            atomic_create(dest, yaml_bytes)

    return stamped



def _core_computed_changed_paths(repo_root: Path, change_path: Path | None = None) -> list[str]:
    """Core-derived dirty paths the Worker is accountable for.

    Worker lists are an expected subset of this set, so it must hold only the
    Worker's own changes. q0 run 20260921T081038Z: the raw git diff also held
    the Core's journals (`.deltafuse/**`), interpreter caches (`__pycache__`)
    and the evidence file this very command had just written, and the Worker
    was told to list them - the same class of defect the leash had.
    """
    try:
        paths = git_dirty_paths(repo_root)
    except LeashError:
        # No git repository (bench sandbox, fresh install): nothing to derive.
        return []
    accepted: set[str] = set()
    if change_path is not None:
        # Specify's output, uncommitted and untouched since the `specified` gate accepted it,
        # is not this phase's change (core/spec_acceptance.py; Fuse-Back shopkit 2026-10-08).
        from deltafuse.core.spec_acceptance import unchanged_since_specified

        accepted = unchanged_since_specified(repo_root, change_path)
    out: list[str] = []
    for raw in paths:
        rel = posix_relpath(raw)
        parts = rel.split("/")
        if is_exempt_path(rel):
            continue  # .deltafuse/**, interpreter caches, the other leash exemptions
        if rel in accepted:
            continue
        if parts[:2] == ["docs", "changes"]:
            # The Change's own bookkeeping, not a product change: its evidence
            # (written by this command), task files `state` rewrites, coverage.
            # q0 run M03 20260921T215701Z asked the Worker to list them.
            continue
        out.append(raw)
    return out

def _task_status(change_path: Path, task: str) -> tuple[str, None] | None:
    """(the task's canonical id, None); None when the task is unknown or unreadable, which is
    refused where it always was. A task holds no status (3.4 П9): its state is computed."""
    from deltafuse.core.transitions import _artifact_file

    try:
        _, task_id = _artifact_file(change_path / "tasks", task, "task")
    except Exception:  # noqa: BLE001
        return None
    return task_id, None


def _task_allowed_paths(change_path: Path, task: str) -> list[str]:
    """The task's declared allowed_paths; empty when the task file cannot be read."""
    from deltafuse.core.frontmatter import parse_frontmatter
    from deltafuse.core.transitions import _artifact_file

    try:
        task_file, _ = _artifact_file(change_path / "tasks", task, "task")
        meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    allowed = meta.get("allowed_paths") if isinstance(meta, dict) else None
    return [str(p) for p in allowed or [] if isinstance(p, str)]


def red_taken_errors(change_path: Path, task: str) -> str | None:
    """Why Red may not be taken again for this task, or None (3.4 П9: from the records, not a status).

    Red belongs to Declare. Once the `declared` gate is recorded the oracle is frozen and consumed;
    while it is not (Declare is open, or a reopen voided it) a task retakes Red - except a task whose
    Red stood through a reopen of another task: its oracle is that task's sibling's, not this step's.

    Gemma 31B shakedown cls-g31s5-m02 (2026-10-05): during Implement, with its Green refused, the
    Worker recorded Red for TASK-001 again, three times, each accepted as authentic. A Red retaken
    there freezes whatever the tests are at that moment.
    """
    from deltafuse.core import gates

    state = gates.fold(change_path)
    if state.chain_errors:
        return None  # the gate names the journal
    reopened = {
        str((row.get("act") or {}).get("id")) for row in state.voids
        if (row.get("act") or {}).get("verdict") == "task" and (row.get("act") or {}).get("status") == "reopened"
    }
    has_red = (Path(change_path) / "evidence" / "red" / f"{task}.yaml").is_file()
    if state.held.get("declared") is None and not (reopened and has_red and task not in reopened):
        return None
    return (
        f"{task}'s Red was recorded in Declare and froze the declared oracle, so Red is not taken "
        "again - that would freeze the tests as they are now. In Implement record green and regression; "
        "if the declared oracle itself is wrong, record Green against it as declared, then say "
        f"`deltafuse done <change-dir> --blocked \"<why>\"` and stop. Nothing was run or recorded"
    )


def _refuse_red_after_declare(change_path: Path, task: str) -> None:
    found = _task_status(change_path, task)
    if found is None:
        return
    why = red_taken_errors(change_path, found[0])
    if why is not None:
        raise EvidenceRunError(why)


def _refuse_red_over_a_siblings_oracle(change_path: Path, task: str, repo_root: Path) -> None:
    """A test another task's Red froze is that task's oracle: this Red may not change it.

    ref-m02-366-1 (2026-10-11): TASK-003, reopened and declared again, rewrote
    `test_interleaved_admits_never_block`, which TASK-002's Red had already frozen. Two Reds then
    froze two bodies of one test, no file could satisfy both, and the run went round Implement
    until it was stopped. The conflict is refused here, while a new test can still be written.
    """
    from deltafuse.core.oracle import red_oracle_changes

    from deltafuse.core.gates import closed_tasks

    closed = {tid for tid, why in closed_tasks(change_path).items() if why == "cancelled"}
    for record in sorted((change_path / "evidence" / "red").glob("*.yaml")):
        sibling = record.stem
        if sibling == task or sibling in closed:
            continue
        frozen = _load_record(record).get("red_oracle_tests")
        if not isinstance(frozen, dict):
            continue
        changes = red_oracle_changes(repo_root, frozen)
        if changes:
            raise EvidenceRunError(
                f"{sibling}'s Red froze its oracle, and the tree no longer matches it: "
                f"{'; '.join(changes)}. A test another task's Red froze is that task's oracle - "
                f"restore it as it was frozen and write a new test for {task}; "
                "nothing was run or recorded"
            )


def sibling_red_tests(change_path: Path, task: str) -> dict[str, str]:
    """Test id -> the other task of this Change whose Red record names it as failing.

    Audit 2026-11-17 (FE-1): a test another task's Red recorded is that task's test. Declare runs
    for every task before Implement, so an earlier task's Red test is still failing, and still
    uncommitted, when the next task takes its Red; read as the next task's own, it made that
    Red authentic while the task's own test already passed. A cancelled task holds no test.
    """
    from deltafuse.core.gates import closed_tasks

    cancelled = {tid for tid, why in closed_tasks(change_path).items() if why == "cancelled"}
    taken: dict[str, str] = {}
    for record in sorted((change_path / "evidence" / "red").glob("*.yaml")):
        sibling = record.stem
        if sibling == task or sibling in cancelled:
            continue
        tests = _load_record(record).get("tests")
        for name in (tests.get("failed") if isinstance(tests, dict) else None) or []:
            taken.setdefault(str(name), sibling)
    return taken


def _refuse_green_for_a_closed_task(change_path: Path, task: str) -> None:
    """A superseded or cancelled task has no Green: it is not implemented.

    ref-m03-346 (2026-10-07): a Green recorded for a task superseded on an already-green Red
    was accepted here and then refused by the implemented gate, with no step left to clear it.
    """
    from deltafuse.core.gates import closed_tasks

    found = _task_status(change_path, task)
    if found is None:
        return
    task_id = found[0]
    status = closed_tasks(change_path).get(task_id)
    if status is not None:
        raise EvidenceRunError(
            f"{task_id} is '{status}': it is not implemented, so it has no Green - "
            + ("its Red already passed and its test stays as regression. " if status == "superseded" else "")
            + "Nothing was run or recorded; go on with the next task `deltafuse next` names"
        )


# --- 3.4 П3: the Core runs the tests from the human's templates ------------------------------------

SCHEMA_V4 = 4
CHECKS_DIR = "checks"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tests_block(kind: str, cases: dict[str, Any]) -> dict[str, Any]:
    """The record's `tests`: the ids by verdict (`failed` - the Red ones, the oracle; `not_run` - the
    refused ones), and every case with its outcome and frame."""
    from deltafuse.core import junit

    def ids(*words: str) -> list[str]:
        return sorted(tid for tid, case in cases.items() if case.red in words)

    return {
        "source": kind,
        "failed": ids(*junit.RED_OK),
        "passed": ids("passed"),
        "not_run": ids(*junit.REFUSED),
        "skipped": ids("skipped"),
        "cases": [cases[tid].as_record() for tid in sorted(cases)],
    }


def _core_payload(change_path: Path, phase: str, task: str | None, run: Any, **fields: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_V4,
        "change": _load_change_id(change_path),
        "task": task,
        "phase": phase,
        "timestamp": _now(),
        "command": _sanitize_command(list(run.command)),
        "exit_code": run.exit_code,
    }
    payload.update(fields)
    payload["summary"] = (run.log[-800:] if run.log else ("timed out" if run.timed_out else "no output"))
    payload["spec_status"] = "unchanged"
    return payload


def _templates_or_refuse(repo_root: Path, route: str, phase: str = "red") -> Any:
    from deltafuse.core import test_runs

    templates = test_runs.load(repo_root)
    if route in ("docs", "ops") and phase != "suite":
        if templates is None or not templates.check:
            raise EvidenceRunError(f"nothing was run: {test_runs.missing_message(route)}")
    elif templates is None or not templates.runs_tests:
        raise EvidenceRunError(f"nothing was run: {test_runs.missing_message(route)}")
    return templates


def _run_core_evidence(change_dir: Path | str, *, phase: str, task: str | None) -> EvidenceOutcome:
    if phase not in {"red", "green", "suite"}:
        raise EvidenceRunError(
            f"Unsupported evidence phase '{phase}': the Core runs red and green for a task, and the whole suite "
            "(`--phase suite`)")
    change_path = Path(change_dir).resolve()
    if not change_path.is_dir():
        raise EvidenceRunError(f"Change package directory not found: {change_path}")
    if phase == "suite":
        if task:
            raise EvidenceRunError("`--phase suite` runs the whole suite and takes no --task")
    elif not task:
        raise EvidenceRunError(f"Evidence phase '{phase}' requires task ID (e.g. TASK-001)")
    repo_root = find_repo_root(change_path)
    route, route_errs = load_change_route(change_path)
    if phase == "red":
        _refuse_red_after_declare(change_path, str(task))
        _refuse_red_over_a_siblings_oracle(change_path, str(task), repo_root)
    if phase == "green":
        _refuse_green_for_a_closed_task(change_path, str(task))
    templates = _templates_or_refuse(repo_root, route, phase)
    if phase == "red":
        if route in ("docs", "ops"):
            return _core_check(change_path, "red", str(task), repo_root, templates, route, route_errs)
        return _core_red(change_path, str(task), repo_root, templates, route, route_errs)
    if phase == "green":
        if route in ("docs", "ops"):
            return _core_check(change_path, "green", str(task), repo_root, templates, route, route_errs)
        return _core_green(change_path, str(task), repo_root, templates, route, route_errs)
    return _core_suite(change_path, repo_root, templates, route_errs)


def _core_red(change_path: Path, task: str, repo_root: Path, templates: Any, route: str,
              route_errs: list[str]) -> EvidenceOutcome:
    """Red (section 4): the task's test files since `decomposed`, run by `select`, judged per test."""
    from deltafuse.core import junit, manifest, test_runs

    files = test_runs.declared_test_files(repo_root, change_path)
    if files is None:
        raise EvidenceRunError(
            "Red is taken in Declare, after the decomposed gate is recorded: the task's tests are the ones written "
            "since then. Nothing was run or recorded")
    from deltafuse.core.context import path_is_listed

    # The task's own: those of its allowed_paths, when it names its test files there (several tasks
    # declare into one tree before any Implement, FE-1); else every test written since `decomposed`.
    allowed = _task_allowed_paths(change_path, task)
    files = [rel for rel in files if path_is_listed(rel, allowed)] or files
    kind = str(templates.kind)
    targets = test_runs.file_targets(repo_root, kind, files)
    if not targets:
        raise EvidenceRunError(
            f"{task} wrote no test since the decomposed gate: Red is taken on a test written (or changed) in "
            "Declare - write the test that shows the missing behaviour first. Nothing was run or recorded")
    timeout = test_runs.timeout_for(change_path, templates)
    try:
        argv = test_runs.fill(templates.select, kind, targets)
        run = test_runs.run(repo_root, argv, templates, timeout=timeout, label=f"red-{task}")
    except test_runs.TestRunError as ex:
        raise EvidenceRunError(f"{ex}; nothing was recorded") from ex
    taken = sibling_red_tests(change_path, task)
    mine = {tid: case for tid, case in run.cases.items()
            if test_runs.in_files(tid, files, kind, repo_root) and tid not in taken}
    refused = [case for case in mine.values() if case.red in junit.REFUSED]
    reds = [case for case in mine.values() if case.red in junit.RED_OK]
    passed = [case for case in mine.values() if case.red == "passed"]
    # Tests of these files that failed and another task's Red holds (FE-1): not this task's Red, and its
    # own passing tests beside them do not make it already-green either.
    held = {tid: taken[tid] for tid, case in run.cases.items()
            if tid in taken and case.red not in ("passed", "skipped") and test_runs.in_files(tid, files, kind, repo_root)}
    errors: list[str] = []
    if run.timed_out:
        result, word = "blocked", "timeout"
        errors.append(test_runs.timeout_message(timeout, templates, change_path))
    elif not run.reported:
        result, word = "blocked", "no-report"
        errors.append(
            "the run left no JUnit report, so no test can be judged (the build may have failed before the tests "
            f"ran); the run exited {run.exit_code}: {run.log[-300:] or 'no output'}")
    elif not mine or (held and not reds and not refused):
        result, word = "blocked", "absent"
        owners = sorted(set(held.values()))
        errors.append(
            f"the runner's report names no failing test of {task}'s own in its test files ({', '.join(files[:5])})"
            + (f": {', '.join(sorted(held)[:5])} failed in {', '.join(owners)}'s Red, so "
               + ("it is" if len(held) == 1 else "they are") + f" {owners[0]}'s - write this task's own failing test"
               + f"; if {owners[0]}'s record took this task's test by mistake, name each task's test file in its "
               "allowed_paths and record both Reds again" if held else ""))
    elif refused:
        result = "blocked"
        word = max((c.red for c in refused), key=lambda w: junit._RANK[w])
        errors += [junit.red_errors(case) for case in sorted(refused, key=lambda c: c.id)]
    elif reds:
        result, word = "expected-failure", "authentic"
    elif passed:
        result, word = "already-green", "already-green"
    else:
        result, word = "blocked", "skipped"
        errors.append(
            f"every test of {task} was skipped or expected to fail (xfail): {', '.join(sorted(mine)[:5])}; a Red "
            "that ran nothing shows neither that the behaviour is missing nor that it is already there")
    payload = _core_payload(
        change_path, "red", task, run, result=result, red=word,
        changed_paths=_posix_paths(_core_computed_changed_paths(repo_root, change_path)),
        test_files=files, tests=_tests_block(kind, mine),
    )
    if errors:
        payload["refused"] = errors
    payload["tree"] = manifest.record_tree(repo_root, change_path, sections=manifest.EVIDENCE_SECTIONS)
    if result == "expected-failure":
        frozen = freeze_red_oracle(repo_root, files, [c.id for c in reds], test_files=files)
        if frozen:
            payload["red_oracle_tests"] = frozen
    dest = change_path / "evidence" / "red" / f"{task}.yaml"
    payload = write_stamped_evidence(dest, payload, repo_root)
    found = list(route_errs) + [f"Red is not authentic: {e}" for e in errors]
    found.extend(_contract_errors_now(change_path, "red", dest, route))
    return EvidenceOutcome(payload=payload, dest=dest, authentic=not found, errors=found)


def check_file(change_path: Path, task: str) -> Path:
    """Where a docs/ops task's check file lives: `checks/<task>.py` in its Change (owner's decision 7)."""
    return change_path / CHECKS_DIR / f"{task}.py"


def _core_check(change_path: Path, phase: str, task: str, repo_root: Path, templates: Any, route: str,
                route_errs: list[str]) -> EvidenceOutcome:
    """docs/ops (owner's decision 7): the Worker writes the check file, the Core runs it by
    `workflow.tests.check`. Its exit code is the verdict; Red freezes it, Green runs it frozen."""
    from deltafuse.core import manifest, test_runs

    script = check_file(change_path, task)
    rel = posix_relpath(script.relative_to(repo_root).as_posix())
    if not script.is_file():
        raise EvidenceRunError(
            f"{task} has no check file: write {rel} (a script that exits 0 when the {route} result is there and "
            "non-zero while it is not); the Core runs it with workflow.tests.check. Nothing was run or recorded")
    timeout = test_runs.timeout_for(change_path, templates)
    try:
        run = test_runs.run_check(repo_root, rel, templates, timeout=timeout)
    except test_runs.TestRunError as ex:
        raise EvidenceRunError(f"{ex}; nothing was recorded") from ex
    errors: list[str] = []
    if run.timed_out:
        result = "blocked"
        errors.append(test_runs.timeout_message(timeout, templates, change_path))
    elif phase == "red":
        result = "already-green" if run.exit_code == 0 else "expected-failure"
    else:
        result = "passed" if run.exit_code == 0 else "failed"
        if result == "failed":
            errors.append(f"the check {rel} exited {run.exit_code}, expected 0")
    fields: dict[str, Any] = {"result": result, "test_files": [rel],
                              "changed_paths": _posix_paths(_core_computed_changed_paths(repo_root, change_path))}
    if phase == "red":
        fields["red"] = {"expected-failure": "authentic", "already-green": "already-green"}.get(result, "timeout")
    payload = _core_payload(change_path, phase, task, run, **fields)
    if errors:
        payload["refused"] = errors
    payload["tree"] = manifest.record_tree(repo_root, change_path, sections=manifest.EVIDENCE_SECTIONS)
    if phase == "green":
        payload["base_revision"] = manifest.base_revision_of(payload["tree"])
    if phase == "red" and result == "expected-failure":
        frozen = freeze_red_oracle(repo_root, [], [], test_files=[rel])
        if frozen:
            payload["red_oracle_tests"] = frozen
    dest = change_path / "evidence" / phase / f"{task}.yaml"
    payload = write_stamped_evidence(dest, payload, repo_root)
    found = list(route_errs) + errors
    if phase == "green":
        red_file = change_path / "evidence" / "red" / f"{task}.yaml"
        found.extend(f"evidence: {e}" for e in green_record_errors(
            red_file, dest, repo_root, route=route, label=f"this Green ({task})"))
    found.extend(_contract_errors_now(change_path, phase, dest, route))
    return EvidenceOutcome(payload=payload, dest=dest, authentic=not found, errors=found)


def _core_green(change_path: Path, task: str, repo_root: Path, templates: Any, route: str,
                route_errs: list[str]) -> EvidenceOutcome:
    """Green (section 5): `select` with the tests Red froze, and nothing else - the oracle's own run
    (decision 4 of 3.4-java.md, for the JVM too) - and the product changed since Red (B-5)."""
    from deltafuse.core import junit, manifest, test_runs

    red_file = change_path / "evidence" / "red" / f"{task}.yaml"
    red = _load_record(red_file)
    frozen_ids = _red_failed_tests(change_path, task)
    if not red or red.get("result") != "expected-failure" or not frozen_ids:
        raise EvidenceRunError(
            f"{task} has no authentic Red whose failed tests Green could run (evidence/red/{task}.yaml): Green "
            "answers the tests Red froze. Nothing was run or recorded")
    kind = str(templates.kind)
    targets = test_runs.id_targets(kind, frozen_ids, red.get("red_oracle_tests"))
    if not targets:
        targets = test_runs.file_targets(repo_root, kind, [str(p) for p in red.get("test_files") or []])
    timeout = test_runs.timeout_for(change_path, templates)
    try:
        run = test_runs.run(repo_root, test_runs.fill(templates.select, kind, targets), templates,
                            timeout=timeout, label=f"green-{task}")
    except test_runs.TestRunError as ex:
        raise EvidenceRunError(f"{ex}; nothing was recorded") from ex
    cases = {tid: run.cases[tid] for tid in frozen_ids if tid in run.cases}
    cases.update(junit.absent_cases(frozen_ids, run.cases))
    not_passing = sorted(tid for tid, case in cases.items() if case.red != "passed")
    payload = _core_payload(
        change_path, "green", task, run, result="passed" if not not_passing and not run.timed_out else "failed",
        changed_paths=_posix_paths(_core_computed_changed_paths(repo_root, change_path)),
        test_files=[str(p) for p in red.get("test_files") or []], tests=_tests_block(kind, cases),
    )
    payload["tree"] = manifest.record_tree(repo_root, change_path, sections=manifest.EVIDENCE_SECTIONS)
    payload["base_revision"] = manifest.base_revision_of(payload["tree"])
    payload["product_changed"] = product_changed(change_path, repo_root, task, red, payload)
    errors: list[str] = []
    if run.timed_out:
        errors.append(test_runs.timeout_message(timeout, templates, change_path))
    elif not run.reported:
        errors.append(f"the run left no JUnit report; it exited {run.exit_code}: {run.log[-300:] or 'no output'}")
    if errors:
        payload["refused"] = errors
    dest = change_path / "evidence" / "green" / f"{task}.yaml"
    payload = write_stamped_evidence(dest, payload, repo_root)
    found = list(route_errs) + errors
    found.extend(f"evidence: {e}" for e in green_record_errors(
        red_file, dest, repo_root, route=route, label=f"this Green ({task})"))
    found.extend(_contract_errors_now(change_path, "green", dest, route))
    return EvidenceOutcome(payload=payload, dest=dest, authentic=not found, errors=found)


def product_changed(change_path: Path, repo_root: Path, task: str, red: dict[str, Any],
                    green: dict[str, Any]) -> list[str]:
    """The task's product paths whose content differs between its Red's and its Green's code manifest:
    under the task's `allowed_paths` and not on the test side (section 5, step 3). A change another
    task made under its own paths does not count."""
    from deltafuse.core import test_runs
    from deltafuse.core.context import path_is_listed
    from deltafuse.core.product_layout import product_layout

    before = test_runs.tree_code(change_path, red)
    after = test_runs.tree_code(change_path, green)
    if before is None or after is None:
        return []
    allowed = _task_allowed_paths(change_path, task)
    layout = product_layout(repo_root)
    return [rel for rel in test_runs.changed_since(before, after)
            if path_is_listed(rel, allowed) and not layout.is_test(rel)]


def _core_suite(change_path: Path, repo_root: Path, templates: Any, route_errs: list[str]) -> EvidenceOutcome:
    """`--phase suite` (section 6): the whole suite on the current manifest, on request - it replaces the
    record of that manifest (a flaky test's only retry). Expected failures are the frozen Red tests of
    tasks with no Green yet."""
    from deltafuse.core import gates, test_runs

    role = "run" if gates.fold(change_path).held.get("decomposed") is not None else "baseline"
    try:
        payload = test_runs.run_suite(change_path, repo_root, templates, role=role)
    except test_runs.TestRunError as ex:
        raise EvidenceRunError(f"{ex}; nothing was recorded") from ex
    dest = test_runs.suite_path(change_path, payload["tree"]["code"])
    errors = list(route_errs) + test_runs.suite_failures(payload)
    return EvidenceOutcome(payload=payload, dest=dest, authentic=not errors, errors=errors)


def run_evidence(
    change_dir: Path | str,
    *,
    phase: str,
    task: str | None = None,
    argv: list[str] | None = None,
) -> EvidenceOutcome:
    """Run the task's tests (Red, Green) or the whole suite, as the Core builds the command from the
    human's `workflow.tests` (3.4 П3), and write the record. A command from the Worker (*argv*) is
    refused: nothing runs.

    The run is judged by the human's settings as committed (`workflow.tests`, `workflow.code_roots`,
    `context.*`; audit 3, B-6), not by an uncommitted edit of `.deltafuse/config.yaml`.
    """
    from deltafuse.core.config import human_settings_as_committed

    try:
        root = find_repo_root(Path(change_dir).resolve())
    except Exception:  # noqa: BLE001 - _run_core_evidence reports a missing Change itself
        root = None
    with human_settings_as_committed(root) if root is not None else contextlib.nullcontext():
        return _run_evidence(change_dir, phase=phase, task=task, argv=argv)


def _run_evidence(
    change_dir: Path | str,
    *,
    phase: str,
    task: str | None = None,
    argv: list[str] | None = None,
) -> EvidenceOutcome:
    if argv:
        # 3.4 П3: the Worker writes no test command; the Core builds every run from `workflow.tests`.
        raise EvidenceRunError(
            "the Core builds the test command from the human's `workflow.tests` (kind, suite, select): "
            "`deltafuse evidence <change-dir> --phase red|green --task <id>`, or `--phase suite`, with nothing "
            "after it. Nothing was run or recorded")
    return _run_core_evidence(change_dir, phase=phase, task=task)
