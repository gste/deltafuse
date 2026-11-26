# Command Line Interface for DeltaFuse Framework.

from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, NoReturn

from deltafuse.core.installer import install, InstallationError
from deltafuse.core.evidence import EvidenceRunError, run_evidence
from deltafuse.core.layout import validate_product_layout
from deltafuse.core.model import KINDS as WRITER_KINDS
from deltafuse.core.board import BoardError, build_board_snapshot
from deltafuse.core.queue import QueueError, load_product_root
from deltafuse.core.decide import DecideError, apply_decision, return_change
from deltafuse.core import gate_password
from deltafuse.core.transitions import already_green_advice
from deltafuse.core.leash import LeashError, load_leash_mode
from deltafuse.core.leash_run import run_leash


class _HintingParser(argparse.ArgumentParser):
    """argparse, plus a guess when a subcommand is not one.

    Workers call the host's tool name as a command (`deltafuse artifact_write`, 8 times in
    the runs of 2026-09-25/26) and got the list of every command back, which does not say
    which one they meant.
    """

    def error(self, message: str) -> NoReturn:
        import difflib

        # The "(choose from ...)" wording is argparse's own and has changed across Python
        # versions (3.10 through 3.14 are all in CI); the choice value itself ("invalid
        # choice: 'x'") has not. Read the valid choices from the subparsers action itself
        # instead of the formatted message, so a wording change cannot silently turn this
        # hint off again.
        wrong = re.search(r"invalid choice: '([^']+)'", message)
        if wrong:
            given = wrong.group(1)
            choices: list[str] = []
            for action in self._subparsers._group_actions if self._subparsers else []:
                if isinstance(action, argparse._SubParsersAction):
                    choices = list(action.choices)
                    break
            words = re.split(r"[_\s]+", given)
            guess = None
            if len(words) > 1 and words[0] in choices:
                guess = " ".join(words)  # artifact_write -> artifact write
            elif choices:
                near = difflib.get_close_matches(given, choices, n=1, cutoff=0.6)
                guess = near[0] if near else None
            if guess:
                message = f"Did you mean: deltafuse {guess} ...?  ({message})"
        super().error(message)


class _Capture:
    """Writes through to a stream and keeps a copy."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self.parts: list[str] = []

    def write(self, text: str) -> int:
        self.parts.append(text)
        return self._stream.write(text)

    def flush(self) -> None:
        self._stream.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def text(self) -> str:
        return "".join(self.parts)


def _journal(start: Path | str, **event: object) -> None:
    from deltafuse.bench.journal import record_event

    record_event(start, **event)


def _fail(start: Path, what: str, error: object, code: int, **event: object) -> int:
    """Journal a refused command, print `<what>: <error>` on stderr, return `code`."""
    event.setdefault("ok", False)  # a caller that places `ok` itself keeps its journal key order
    _journal(start, **event, errors=[str(error)])
    print(f"{what}: {error}", file=sys.stderr)
    return code


def _pin_refusal(change_dir: Path, cmd: str, **event: object) -> int | None:
    """Exit code 2 and the reason when this Core is not the one the product pins, else None
    (audit 2026-11, FL-11, FW-10). `next` and `done` ask in the Core itself."""
    from deltafuse.core.fsm import find_repo_root, product_pin_errors

    try:
        errors = product_pin_errors(find_repo_root(Path(change_dir).resolve()))
    except OSError:
        return None
    if not errors:
        return None
    _journal(change_dir, cmd=cmd, ok=False, errors=errors, n_errors=len(errors), **event)
    _print_errors(f"{cmd} refused: the product's lock does not match:", errors)
    return 2


def _print_errors(header: str, errors: list[str]) -> None:
    print(header, file=sys.stderr)
    for err in errors:
        print(f"  - {err}", file=sys.stderr)


def _report(cmd: str, target: Path, errors: list[str], failed: str, valid: str, **event: object) -> int:
    """Journal a validator's verdict; list the errors on stderr (exit 1) or print `valid` (exit 0)."""
    _journal(target, cmd=cmd, ok=not errors, errors=errors, n_errors=len(errors), **event)
    if errors:
        _print_errors(f"{failed} for {target} with {len(errors)} error(s):", errors)
        return 1
    print(valid)
    return 0


def _stdin_is_console() -> bool:
    """True when stdin is an interactive terminal a human types into.

    On Windows `isatty()` is True for any character device, the NUL device too: `decide < NUL`,
    what an agent's shell often gives a command, passed the check, and getpass - which reads
    the console, not stdin - then waited for ever (df-gates #9). There only a console handle,
    one GetConsoleMode accepts, counts.
    """
    try:
        if not sys.stdin.isatty():
            return False
    except (AttributeError, ValueError, OSError):
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt

    try:
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    except (AttributeError, ValueError, OSError):
        return False
    mode = ctypes.c_uint32()
    return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)))


def _read_secret(prompt: str, hint: str = "") -> str:
    """Read a secret from the terminal; refuse when no human is at one."""
    import getpass

    if not _stdin_is_console():
        raise gate_password.GatePasswordError(
            "the Human Gate password is read only from an interactive terminal" + hint
        )
    return getpass.getpass(prompt)


def _gate_password_prompt(command: str = "") -> str:
    hint = f"; open one at the product root and run: {command}" if command else ""
    return _read_secret("Human Gate password: ", hint)


def _capability_command(args) -> int:
    """Propose a capability the catalog does not have yet, as a draft (q8).

    Routing refuses a name the catalog does not hold, and the catalog is
    writable only in Specify - after the `analyzed` gate. A Change that needs
    a new capability had no legal move in Analyze at all.
    """
    from deltafuse.core import capability

    try:
        root = load_product_root(Path(args.path).resolve())
    except QueueError as ex:
        print(f"capability: {ex}", file=sys.stderr)
        return 2
    try:
        written = capability.propose_capability(
            root,
            args.name,
            summary=args.summary,
            spec=args.spec,
            code_roots=args.code_root or [],
            change=Path(args.change).resolve(),
        )
    except capability.CapabilityError as ex:
        print(f"capability: {ex}", file=sys.stderr)
        return 1
    print(
        f"capability: {written['capability']} proposed as a draft in {written['path']}; "
        f"its spec is {written['spec']} (Specify writes it) and the human makes it "
        "active when accepting the specification"
    )
    return 0


def _gate_password_command(action: str, target: Path) -> int:
    try:
        root = load_product_root(target.resolve())
    except QueueError as ex:
        print(f"gate-password: {ex}", file=sys.stderr)
        return 2
    enabled = gate_password.is_enabled(root)
    if action == "status":
        print(f"gate-password: {'enabled' if enabled else 'disabled'}")
        return 0
    try:
        current = _read_secret("Current password: ") if enabled else None
        if action == "clear":
            gate_password.clear_password(root, current)
            print("gate-password: disabled")
            return 0
        new = _read_secret("New password: ")
        if new != _read_secret("Repeat new password: "):
            print("gate-password: the passwords differ; nothing changed", file=sys.stderr)
            return 1
        gate_password.set_password(root, new, current=current)
    except gate_password.GatePasswordError as ex:
        print(f"gate-password: {ex}", file=sys.stderr)
        return 1
    print(f"gate-password: enabled ({gate_password.PASSWORD_REL}; stores a salted hash only)")
    return 0

def _artifact_write_command(args: argparse.Namespace) -> int:
    """`deltafuse artifact write`: one file and its `write` record (3.4 П10). Exit 0 written or no-op, 1 refused
    (the kind's form with the errors), 2 cannot run."""
    from deltafuse.core.artifact_reader import ArtifactReaderError, strict_parse_json
    from deltafuse.core.writer import Refused, WriterError, write

    max_bytes = 1024 * 1024

    def fail(code: str, message: str) -> int:
        if args.json:
            print(json.dumps({"ok": False, "error": {"code": code, "message": message}}, ensure_ascii=False, indent=2))
        print(f"artifact write: [{code}] {message}", file=sys.stderr)
        return 2

    try:
        if args.input == "-":
            raw_bytes = sys.stdin.buffer.read(max_bytes + 1) if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8")
        else:
            source = Path(args.input)
            if not source.is_file():
                return fail("file_not_found", f"input file not found: {args.input}")
            raw_bytes = source.read_bytes()
        raw_json = strict_parse_json(raw_bytes, max_bytes=max_bytes)
        result = write(Path(args.change), args.kind, raw_json)
    except ArtifactReaderError as ex:
        return fail(ex.code, f"input is not valid JSON: {ex.message}")
    except WriterError as ex:
        return fail(ex.code, str(ex))
    except Refused as ex:
        if args.json:
            print(json.dumps({"ok": False, "form": ex.form or {"kind": ex.kind, "errors": [
                {"path": p.path, "message": p.message} for p in ex.problems]}}, ensure_ascii=False, indent=2))
        lines = "\n".join(f"  {p.path}: {p.message}" for p in ex.problems)
        print(f"artifact write: [refused] {args.kind}:\n{lines}\n"
              "The kind's form, with what the Core knows filled in: deltafuse artifact write ... --json",
              file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"artifact write: {result['operation']} {result.get('target')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Bound installation/registry failures at the public Artifact CLI boundary."""
    from deltafuse.core.artifact_registry import ArtifactRegistryError
    from deltafuse.core.assets import AssetError

    raw = list(sys.argv[1:] if argv is None else argv)
    writes = len(raw) > 1 and raw[0] == "artifact" and raw[1] == "write"
    out, err = sys.stdout, sys.stderr
    cap_out = cap_err = None
    if writes:
        cap_out, cap_err = _Capture(out), _Capture(err)
        sys.stdout, sys.stderr = cap_out, cap_err
    code: int | None = None
    try:
        try:
            code = _main(raw)
        except SystemExit as ex:
            code = ex.code if isinstance(ex.code, int) else 2
            raise
        except (ArtifactRegistryError, AssetError) as ex:
            if not raw or raw[0] != "artifact":
                raise
            message = str(ex)[:512]
            if "--json" in raw:
                print(json.dumps({"ok": False, "error": {
                    "code": "asset_resolution_failed", "stage": "schema",
                    "path": "/", "message": message,
                    "hint": "Reinstall a verified framework bundle; in a source checkout run scripts/sync_assets.py.",
                }}, ensure_ascii=False, indent=2))
            print(f"Artifact assets unavailable: {message}", file=sys.stderr)
            code = 5
        return code
    finally:
        if writes and cap_out is not None and cap_err is not None:
            sys.stdout, sys.stderr = out, err
            _journal_artifact_write(raw, 1 if code is None else code, cap_out.text(), cap_err.text())


def _flag(raw: list[str], *names: str) -> str | None:
    for i, item in enumerate(raw):
        if item in names and i + 1 < len(raw):
            return raw[i + 1]
        for name in names:
            if item.startswith(name + "="):
                return item.split("=", 1)[1]
    return None


def _journal_artifact_write(raw: list[str], code: int, out: str, err: str) -> None:
    """One journal line per Artifact Writer call: what, and why it was refused.

    `artifact write` left no trace in the command journal, so a Worker that fought the
    Writer for 20 calls and one that never touched it looked the same to every metric.
    """

    errors: list[str] = []
    if code != 0:
        text = err.strip() or out.strip()
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("usage:"):
                errors.append(line[:400])
        errors = errors[:5] or [f"exit {code}"]
        found = re.search(r"\[(\w+)\]", " ".join(errors))
    else:
        found = None
    change = _flag(raw, "--change", "-c") or "."
    _journal(
        Path(change),
        cmd="artifact",
        sub=raw[1],
        kind=_flag(raw, "--kind", "-k"),
        identity=_flag(raw, "--identity"),
        ok=code == 0,
        refusal=found.group(1) if found else None,
        errors=errors or None,
    )


def _main(argv: list[str] | None = None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = _HintingParser(prog="deltafuse", description="DeltaFuse Specification-Driven AI Engineering Tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    raw = list(sys.argv[1:] if argv is None else argv)
    evidence_argv: list[str] = []
    if raw and raw[0] == "evidence" and "--" in raw:
        cut = raw.index("--")
        evidence_argv = raw[cut + 1 :]
        raw = raw[:cut]

    # init command
    init_parser = subparsers.add_parser("init", help="Initialize DeltaFuse product layout")
    init_parser.add_argument("target", nargs="?", default=".", help="Target product directory (default: current dir)")
    init_parser.add_argument("--force", "-f", action="store_true", help="Force upgrade/overwrite existing lock")
    init_parser.add_argument("--agents-md", choices=["prompt", "bridge", "preserve", "replace"], default=None,
                             help="Host instruction integration: prompt (TTY), bridge, preserve, or replace")

    # new command (DF3-005 / C-03): deterministic Change scaffolding
    new_parser = subparsers.add_parser("new", help="Scaffold a minimal Change package (does not close Intake)")
    new_parser.add_argument("product_path", nargs="?", default=".", help="Product root (default: current dir)")
    # 3.4 П6: the Core gives the id (CHG-<yyyymmdd>-<words of the title>-<4 hex>); a positional id is an error.
    new_parser.add_argument("change_id", nargs="?", default=None, help=argparse.SUPPRESS)
    new_parser.add_argument("--route", default="code", choices=["code", "docs", "ops"], help="Change route")
    new_parser.add_argument("--title", default=None,
                            help="Short Change title (required); the Core makes the Change id from its words")
    new_parser.add_argument(
        "--intent", default="feature",
        choices=["feature", "bugfix", "refactor", "maintenance", "documentation", "unknown"],
        help="What the Change is (fixed when Intake closes; the Writer may correct it until then)",
    )
    new_parser.add_argument("--json", action="store_true", help="Write JSON to stdout")

    layout_parser = subparsers.add_parser("validate-layout", help="Validate product repository layout, locks, and adapters")
    layout_parser.add_argument("product_path", nargs="?", default=".", help="Path to product repository root (default: current dir)")

    # evidence command (WK-002)
    ev_parser = subparsers.add_parser(
        "evidence",
        help="Run the task's tests (red, green) or the whole suite as the Core builds them from workflow.tests, "
        "and write evidence/red|green|suite YAML",
    )
    ev_parser.add_argument("change_path", help="Path to Change package directory")
    ev_parser.add_argument(
        "--phase", "-p", required=True, choices=["red", "green", "suite"],
        help="red or green of a task; suite: the whole suite on the current tree, on request",
    )
    ev_parser.add_argument("--task", "-t", default=None, help="Task id (TASK-NNN); required for red/green, forbidden for suite")

    # next / work queue (WK-003)
    next_parser = subparsers.add_parser(
        "next", help="The first requirement that does not hold, and whose it is (no LLM, read only)"
    )
    next_parser.add_argument("path", nargs="?", default=".",
                             help="Product root or Change package directory (default: current dir)")
    next_parser.add_argument("--json", action="store_true", help="Write the answer as JSON (schema 2)")
    next_parser.add_argument("--human", action="store_true", help="Write the same answer as text")
    next_parser.add_argument(
        "--explain", action="store_true",
        help="With a Change directory: every gate and each requirement's answer (read only)",
    )

    done_parser = subparsers.add_parser(
        "done", help="Record what now holds for the Change: the step's done, then each gate whose requirements hold"
    )
    done_parser.add_argument("change_path", help="Path to the Change directory")

    # 3.4 П5: the Worker's problem for the human
    issue_parser = subparsers.add_parser(
        "issue", help="Raise a problem the Worker cannot solve in its step: one record; `next` halts for the human"
    )
    issue_parser.add_argument("change_path", help="Path to the Change directory")
    issue_parser.add_argument("--task", default=None, help="The task the problem is about (TASK-NNN)")
    issue_parser.add_argument("--note", required=True, help="What is wrong")
    issue_parser.add_argument("--json", action="store_true", help="Write JSON to stdout")
    done_parser.add_argument("--json", action="store_true", help="Write the answer as JSON (next's schema 2 + recorded)")

    decide_parser = subparsers.add_parser(
        "decide", help="Apply a Human Gate choice after the human answers (no LLM, no auto-accept)"
    )
    decide_parser.add_argument("path", nargs="?", default=".",
                               help="Product root, or Change directory for --spec")
    decide_parser.add_argument("--decision", "-d", default=None, help="DEC id or docs/decisions/*.md path")
    decide_parser.add_argument("--spec", action="store_true",
                               help="Apply the specification Human Gate (spec-delta.md on the Change path)")
    decide_parser.add_argument(
        "--task", default=None,
        help="Cancel this task of the Change on the path (--status cancelled --note)",
    )
    decide_parser.add_argument(
        "--plan", action="store_true",
        help="The plan Human Gate (`plan` in workflow.human_gates): accept the Change's write set (--status "
        "accepted); `deltafuse return --to decompose` sends it back",
    )
    decide_parser.add_argument(
        "--allow", nargs="+", default=None, metavar="PATH",
        help="The human's allowance: these files, with their bytes now (or their removal), are changed outside any "
        "Change - the leash passes them while the bytes stay the same (a directory is expanded; no globs; --note "
        "required)",
    )
    decide_parser.add_argument(
        "--status", default=None,
        choices=["accepted", "rejected", "cancelled", "duplicate", "superseded", "not-reproduced"],
        help="Recorded human choice (rejected: a Decision, or --close; cancelled: only with --task; duplicate, "
        "superseded, not-reproduced: only with --close)",
    )
    decide_parser.add_argument(
        "--close", action="store_true",
        help="Close the Change on the path without converging it (--status rejected, duplicate, superseded "
        "or not-reproduced; --note with the rationale, naming the other CHG-NNN for duplicate/superseded)",
    )
    decide_parser.add_argument(
        "--dismiss", type=int, default=None, metavar="SEQ",
        help="Dismiss the Worker's open issue (its journal seq) with --note: the step goes on as it is",
    )
    decide_parser.add_argument(
        "--note", default=None,
        help="The human's reason: required with --task and --close; with --decision the answer (required); "
        "optional with --spec and --plan",
    )
    decide_parser.add_argument("--json", action="store_true", help="Write JSON to stdout")

    # 3.4 П5: the human sends a Change back to a step
    return_parser = subparsers.add_parser(
        "return", help="The human returns a Change to a step, with the reason (no LLM; before `converged`)"
    )
    return_parser.add_argument("path", help="The Change directory")
    return_parser.add_argument("--to", required=True,
                               choices=["intake", "analyze", "specify", "decompose", "declare", "implement"],
                               help="The step that runs again; its gate and every later one are void")
    return_parser.add_argument("--task", default=None,
                               help="With --to declare or implement: the one task whose Red or Green is taken again")
    return_parser.add_argument("--note", required=True, help="Why: it goes into the instruction of the step")
    return_parser.add_argument("--json", action="store_true", help="Write JSON to stdout")

    # Human Gate password: interactive only, never a flag or an environment
    # variable - anything a Worker's shell can pass, a Worker can pass.
    gpw_parser = subparsers.add_parser(
        "gate-password", help="Set, clear or show the optional Human Gate password (interactive only)"
    )
    gpw_parser.add_argument("action", choices=["set", "clear", "status"])
    gpw_parser.add_argument("path", nargs="?", default=".", help="Product root")

    cap_parser = subparsers.add_parser(
        "capability", help="Propose a capability the catalog does not have yet (draft, Analyze)"
    )
    cap_sub = cap_parser.add_subparsers(dest="capability_command", required=True)
    cap_propose = cap_sub.add_parser("propose", help="Add <domain>.<capability> to the catalog as a draft")
    cap_propose.add_argument("name", help="<domain>.<capability>, e.g. monitoring.usage_stats")
    cap_propose.add_argument("--summary", required=True, help="One line: what it is responsible for")
    cap_propose.add_argument("--spec", required=True, help="Spec file Specify will write, under docs/spec/")
    cap_propose.add_argument("--code-root", action="append", default=[],
                             help="Code root it will own (repeatable)")
    cap_propose.add_argument("--path", default=".", help="Product root")
    cap_propose.add_argument("--change", required=True,
                             help="The Change directory that needs it: its journal records the proposal")

    # board snapshot (FM-001)
    board_parser = subparsers.add_parser("board",
                                         help="Emit a read-only fuse-map board snapshot (no product writes)")
    board_parser.add_argument("product_path", nargs="?", default=".",
                              help="Product repository root (default: current dir)")
    board_parser.add_argument(
        "--json", action="store_true", default=True,
        help="Write the snapshot JSON to stdout (default; the only stdout on success)",
    )
    board_parser.add_argument("--archive", action="store_true", help="Include archived Change cards")

    # validate-config (DF3-009 item 5): one validator for config contracts
    cfg_parser = subparsers.add_parser("validate-config",
                                       help="Validate .deltafuse/config.yaml as one contract")
    cfg_parser.add_argument("product_path", nargs="?", default=".")
    cfg_parser.add_argument("--json", action="store_true")

    # 3.4 П6: what the closed Changes pin, after a merge - the product's state, not a range (that is the leash)
    check_parser = subparsers.add_parser(
        "check",
        help="Judge whether the tree still holds what the closed Changes pinned (accepted sections, frozen tests, "
        "the requirements they guard, one directory per id) and run the whole suite; exit 0 green, 1 findings, "
        "2 cannot judge",
    )
    check_parser.add_argument("product_path", nargs="?", default=".", help="Product root (default: current dir)")
    check_parser.add_argument("--base", default=None,
                              help="Only for the description: the Changes whose directories `git diff <base>...HEAD` "
                              "names came in (default: at a merge commit, those of its second parent)")
    check_parser.add_argument("--ci", action="store_true",
                              help="Write nothing (no record of the check, no intake): the output and the exit code")
    check_parser.add_argument("--json", action="store_true", help="Write JSON to stdout (schema 1)")

    leash_parser = subparsers.add_parser("leash",
                                         help="Check git diff against the current write envelope (no LLM)")
    leash_parser.add_argument("path", nargs="?", default=".", help="Product root (default: current dir)")
    leash_parser.add_argument("--json", action="store_true", help="Write JSON to stdout")
    leash_parser.add_argument(
        "--base", default=None,
        help="Exact base SHA: diff the committed range base...head (from the merge base) instead of the local worktree (DF3-003)",
    )
    leash_parser.add_argument("--head", default=None, help="Exact head SHA (default: HEAD); requires --base")
    leash_parser.add_argument("--file", action="append", default=[], dest="files",
                              help="Relative path to check instead of git diff (repeatable)")

    # artifact command (AW-11)
    art_parser = subparsers.add_parser("artifact", help="Typed Artifact Writer CLI operations (AW-11)")
    art_sub = art_parser.add_subparsers(dest="artifact_cmd", required=True)
    art_write = art_sub.add_parser(
        "write", help="Create or update a Change artifact: fields plus a prose body (the Worker's path)"
    )
    art_write.add_argument("--kind", "-k", required=True, help=" | ".join(WRITER_KINDS))
    art_write.add_argument("--change", "-c", required=True, help="Change directory")
    art_write.add_argument(
        "--input", "-i", required=True,
        help='JSON file (or - for stdin): {"identity"?, "fields": {...}, "body"?}',
    )
    art_write.add_argument("--json", action="store_true", help="Output the result, or the refusal's form, as JSON")

    args = parser.parse_args(raw)

    if args.command == "init":
        try:
            result = install(target_dir=args.target, force=args.force, agents_md=args.agents_md)
            print(f"DeltaFuse {result.version} successfully installed into {result.target_dir}")
            print(f"Content hash: sha256:{result.content_hash}")
            target = str(result.agents_md_target) if result.agents_md_target else "none"
            print(f"agents_md_mode: {result.agents_md_mode}; effective target: {target}")
            if result.agents_md_mode == "preserve":
                print("Host instruction files were preserved; activate DeltaFuse explicitly with /run or deltafuse next --json.")
            if result.adapter_mode == "link":
                print("Adapter skills are relative links into the nested framework checkout.")
            if result.moved_legacy:
                print(f"Moved the 3.3 journals as they are to docs/archive/legacy-3.3/ ({len(result.moved_legacy)} files).")
            if result.record is not None:
                rel = result.record.relative_to(result.target_dir).as_posix()
                print(f"Recorded what init wrote in {rel}: commit it with the upgrade "
                      f"(`git add -f {rel}` when .deltafuse/ is excluded from git) - the hook passes the "
                      "upgrade commit by it, no --no-verify.")
            # The installed product is checked here, where it was made: lock, config, adapter
            # skills against the lock; `deltafuse validate-layout` runs the same check on request.
            errors = validate_product_layout(result.target_dir)
            if errors:
                _print_errors(f"Installed, but the product layout at {result.target_dir} is invalid "
                              f"with {len(errors)} error(s):", errors)
                return 1
            return 0
        except InstallationError as e:
            print(f"Installation Error: {e}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Unexpected error during installation: {e}", file=sys.stderr)
            return 2

    elif args.command == "new":
        from deltafuse.core.scaffold import ScaffoldError, scaffold_change

        if args.change_id is not None or not (args.title or "").strip():
            given = f"new takes no Change id ({args.change_id!r}): the Core gives it" if args.change_id is not None                 else "new needs --title"
            new_parser.error(f'{given} - deltafuse new <product-root> --title "<title>" --intent <intent>')
        # FW-10: a Change is not opened under a Core the product does not pin.
        refused = _pin_refusal(Path(args.product_path), "new")
        if refused is not None:
            return refused
        try:
            change_dir = scaffold_change(Path(args.product_path), route=args.route, title=args.title,
                                         intent=args.intent)
        except ScaffoldError as se:
            print(f"new failed: {se}", file=sys.stderr)
            return 1
        change_id = change_dir.name
        payload = {"ok": True, "change": change_id, "path": str(change_dir), "route": args.route,
                   "intent": args.intent}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"new: {change_id} at {change_dir} (Intake stays open)")
        return 0

    elif args.command == "validate-layout":
        target = Path(args.product_path)
        errors = validate_product_layout(target)
        # FW-10: "is valid" under a Core the lock does not pin was the one answer left.
        from deltafuse.core.lock import product_pin_errors

        try:
            pin = product_pin_errors(target.resolve())
        except OSError:
            pin = []
        errors += [f"this Core is not the one the product pins: {e}" for e in pin if not any(e in known for known in errors)]
        valid = f"DeltaFuse product layout at {target} is valid."
        return _report("validate-layout", target, errors, "Product layout validation failed", valid)

    elif args.command == "evidence":
        target = Path(args.change_path)
        refused = _pin_refusal(target, "evidence", phase=args.phase, task=args.task)
        if refused is not None:
            return refused
        try:
            outcome = run_evidence(target, phase=args.phase, task=args.task, argv=evidence_argv)
        except EvidenceRunError as ex:
            return _fail(target, "Evidence run failed", ex, 2, cmd="evidence", phase=args.phase,
                         task=args.task)
        errors = list(outcome.errors or [])
        red = outcome.payload.get("red")
        _journal(target, cmd="evidence", phase=args.phase, task=args.task, ok=bool(outcome.authentic),
                 errors=errors, n_errors=len(errors), **({"red": red} if red else {}))
        print(f"Wrote {outcome.dest}")
        if outcome.authentic:
            print("Evidence is authentic.")
            if (
                args.phase == "red"
                and outcome.payload.get("result") == "already-green"
            ):
                # The record is an honest observation, but it is a stop, not a
                # green light: there is no failure for Implement to remove, and
                # the implemented gate refuses an already-green Red. "Return it
                # upstream" named no command, and the Worker declared the task seven
                # times over (cls-g31g-m02b, 2026-10-04): say what closes it.
                print(already_green_advice(args.change_path, str(args.task)), file=sys.stderr)
            return 0
        _print_errors("Evidence is not authentic:", outcome.errors)
        return 1

    elif args.command == "next":
        from deltafuse.core.protocol import ProtocolError, exit_code, explain, next_payload, render_explain, render_text

        target = Path(args.path)
        mode = "explain" if args.explain else "json" if args.json else "human" if args.human else "text"
        if args.explain:
            if not (target.resolve() / "change.yaml").is_file():
                return _fail(target, "next --explain", "give it a Change directory", 2, cmd="next", mode=mode)
            data = explain(target)
            _journal(target, cmd="next", ok=True, mode=mode, change=data["change"])
            print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else render_explain(data))
            return 0
        try:
            data, root = next_payload(target)
        except ProtocolError as ex:
            return _fail(target, "Next failed", ex, 2, cmd="next", mode=mode)
        code = exit_code(data)
        requirement = data.get("requirement") or {}
        _journal(
            target, cmd="next", ok=code == 0, mode=mode, step=data.get("step"), change=data.get("change"),
            requirement=requirement.get("id"), owner=requirement.get("owner"),
            halt=(data.get("halt") or {}).get("kind"),
        )
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            # FW-13: every text mode says what the --json answer carries in `warnings`, on stderr.
            for warning in data.get("warnings") or []:
                print(f"deltafuse: warning: {warning}", file=sys.stderr)
            print(render_text(data))
        return code

    elif args.command == "done":
        from deltafuse.core.protocol import ProtocolError, done, render_text

        target = Path(args.change_path)
        try:
            data, code = done(target)
        except ProtocolError as ex:
            return _fail(target, "done refused", ex, 2, cmd="done")
        requirement = data.get("requirement") or {}
        _journal(
            target, cmd="done", ok=code == 0, recorded=list(data.get("recorded") or []),
            gate=data.get("gate"), requirement=requirement.get("id"), owner=requirement.get("owner"),
            halt=(data.get("halt") or {}).get("kind"), errors=list(data.get("errors") or []),
            n_errors=len(data.get("errors") or []),
        )
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            for warning in data.get("warnings") or []:
                print(f"deltafuse: warning: {warning}", file=sys.stderr)
            for note in data.get("leash") or []:
                print(f"done: {note}", file=sys.stderr)
            print(render_text(data))
        return code

    elif args.command == "decide":
        target = Path(args.path)
        which = (f"--decision {args.decision}" if args.decision else f"--task {args.task}" if args.task
                 else "--close" if args.close else "--plan" if args.plan
                 else f"--dismiss {args.dismiss}" if args.dismiss is not None
                 else "--allow " + " ".join(args.allow) if args.allow else "--spec")
        try:
            result = apply_decision(
                target, status=args.status, allow=args.allow, decision=args.decision, spec=args.spec, plan=args.plan,
                task=args.task, note=args.note, close=args.close, dismiss=args.dismiss,
                password_prompt=lambda: _gate_password_prompt(
                    f"deltafuse decide {args.path} {which}" + (f" --status {args.status}" if args.status else "")
                ),
            )
        except (DecideError, QueueError) as ex:
            return _fail(target, "Decide failed", ex, 1 if isinstance(ex, DecideError) else 2, cmd="decide")
        _journal(
            target,
            cmd="decide",
            ok=bool(result.get("ok")),
            gate=result.get("gate"),
            status=result.get("status"),
            decision=result.get("decision"),
            errors=list(result.get("gate_errors") or []) if not result.get("ok") else [],
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"decide: {result.get('gate')} {result.get('status')}")
            if result.get("decision"):
                print(f"decision: {result['decision']}")
            if result.get("change_status"):
                print(f"change_status: {result['change_status']}")
            for rel in result.get("written") or []:
                print(f"wrote: {rel}")
            for rel, digest in (result.get("allowed") or {}).items():
                print(f"allowed: {rel} ({digest if digest == 'deleted' else digest[:12]})")
            if result.get("commit"):
                print(f"next: {result['commit']}")
            for err in result.get("gate_errors") or []:
                print(f"gate: {err}", file=sys.stderr)
        return 0 if result.get("ok") else 1

    elif args.command == "return":
        target = Path(args.path)
        try:
            result = return_change(
                target, to=args.to, task=args.task, note=args.note,
                password_prompt=lambda: _gate_password_prompt(
                    f"deltafuse return {args.path} --to {args.to}" + (f" --task {args.task}" if args.task else "")
                ),
            )
        except (DecideError, QueueError) as ex:
            return _fail(target, "Return failed", ex, 1 if isinstance(ex, DecideError) else 2, cmd="return")
        _journal(target, cmd="return", ok=True, to=args.to, task=args.task)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"return: {args.to}" + (f" {args.task}" if args.task else ""))
            if result.get("change_status"):
                print(f"change_status: {result['change_status']}")
            for rel in result.get("written") or []:
                print(f"wrote: {rel}")
            # GAP-REOPEN-COMMIT (Fuse-Back, 2026-10-21): the leash knows these writes are the human's, but a
            # step's diff reads clearest against a commit that holds them.
            print("next: commit these changes before the next step")
        return 0

    elif args.command == "issue":
        from deltafuse.core.protocol import ProtocolError, Refused, issue

        target = Path(args.change_path)
        try:
            result = issue(target, task=args.task, note=args.note)
        except Refused as ex:
            return _fail(target, "issue refused", ex, 1, cmd="issue")
        except ProtocolError as ex:
            return _fail(target, "issue refused", ex, 2, cmd="issue")
        _journal(target, cmd="issue", ok=True, task=args.task, step=result.get("step"))
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"issue: {result['issue']} ({result['step']}" + (f", {result['task']}" if result.get("task") else "")
                  + "); `deltafuse next` halts for the human")
        return 0

    elif args.command == "capability":
        return _capability_command(args)

    elif args.command == "gate-password":
        return _gate_password_command(args.action, Path(args.path))

    elif args.command == "check":
        from deltafuse.core.check import judge, render

        data = judge(Path(args.product_path), base=args.base, write=not args.ci)
        _journal(Path(args.product_path), cmd="check", ok=data["exit"] == 0, n_errors=len(data["findings"]),
                 errors=[str(f.get("rule")) for f in data["findings"]])
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(render(data))
        return int(data["exit"])

    elif args.command == "leash":
        if args.head and not args.base:
            print("leash: --head requires --base", file=sys.stderr)
            return 1
        target = Path(args.path)
        try:
            payload = run_leash(target, base=args.base, head=args.head, files=args.files)
            root = load_product_root(target.resolve() if (target.resolve() / "change.yaml").is_file() else target)
            errors = payload["violations"]
            mode = payload["mode"]
            skipped = payload["skipped"]
            _journal(root, cmd="leash", ok=payload["ok"], errors=errors, n_errors=len(errors),
                     skipped=skipped)
            # FW-13: the payload's warnings go to stderr in both modes, so `--json` stdout stays
            # one document; the note says why nothing was judged, where the text mode used to
            # answer "no write envelope" for the first commit and for a base without DeltaFuse.
            for warning in payload.get("warnings") or []:
                print(f"deltafuse: warning: {warning}", file=sys.stderr)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            elif skipped:
                print(f"leash: not judged: {payload.get('note')}")
            elif errors:
                if payload.get("note"):
                    print(f"leash: {payload['note']}")
                _print_errors(f"leash: {len(errors)} path(s) outside the write sets of this diff", errors)
            else:
                print("leash: every changed path is in a write set of this diff, or allowed")
            if errors and mode != "advisory":
                return 1
            return 0
        except (QueueError, LeashError) as ex:
            _journal(target, cmd="leash", ok=False, errors=[str(ex)])
            print(f"Leash failed: {ex}", file=sys.stderr)
            # Advisory never stands in the way: the pre-commit hook it installs runs on
            # the very first commit of a fresh product, where there is no HEAD to diff.
            try:
                advisory = load_leash_mode(load_product_root(target.resolve())) == "advisory"
            except Exception:
                advisory = False
            return 0 if advisory else 2

    elif args.command == "board":
        target = Path(args.product_path)
        try:
            snapshot = build_board_snapshot(target, include_archive=args.archive)
        except BoardError as ex:
            return _fail(target, "Board failed", ex, 2, cmd="board")
        _journal(target, cmd="board", ok=True)
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        return 0

    elif args.command == "validate-config":
        from deltafuse.core.config import validate_config

        errors = validate_config(Path(args.product_path))
        _journal(Path(args.product_path), cmd="validate-config", ok=not errors, errors=errors, n_errors=len(errors))
        if args.json:
            # Codebase audit 2026-10-21: the JSON was followed by the "valid" line and exit 0,
            # errors or not - unparseable output with a passing code.
            print(json.dumps({"ok": not errors, "errors": errors}, ensure_ascii=False, indent=2))
            return 1 if errors else 0
        if errors:
            for e in errors:
                print(f"config: {e}", file=sys.stderr)
            return 1
        print("config: .deltafuse/config.yaml is a valid v3 contract")
        return 0

    elif args.command == "artifact":
        return _artifact_write_command(args)

    return 0


if __name__ == "__main__":
    sys.exit(main())
