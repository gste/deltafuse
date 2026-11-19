# Finite State Machine and Gatekeeper rules engine for DeltaFuse Change packages.

from __future__ import annotations
from pathlib import Path
from typing import Any, Iterator
import re
import yaml
from deltafuse.core.frontmatter import parse_frontmatter, yaml_error_hint
from deltafuse.core.context import (
    validate_context_budget,
    validate_task_context_budget,
    product_task_budget,
    validate_paths_against_globs,
    path_is_listed,
    phase_write_globs,
    task_write_globs,
    load_change_route,
    is_product_code_path,
    code_write_globs,
    product_root_of,
)
from deltafuse.core.graph import topological_sort, DependencyCycleError
from deltafuse.core.product_layout import product_layout
from deltafuse.core.analyze import uncovered_primary_capabilities, unrouted_name_family_errors
from deltafuse.core.specify import spec_delta_outside_slice_files
from deltafuse.core.integrity import (
    extract_claims_from_request,
    validate_coverage_completeness,
    draft_spec_files,
    validate_spec_ref,
    validate_decision_ref,
    find_unresolved_decisions_for_change,
    find_unrecorded_terminal_decisions_for_change,
    load_capability_catalog,
    spec_ref_is_under_docs_spec,
    validate_catalog_capability_specs,
    scan_changed_paths_for_private_test_access,
)
from deltafuse.core import manifest as manifest_module
from deltafuse.core.receipts import TERMINAL_STATUSES
from deltafuse.core.schemas import SchemaRegistry
from deltafuse.core.test_reports import no_test_error, no_test_ran, suite_errors

VALID_CHANGE_STATUSES = {
    "normalized",
    "analyzing",
    "blocked-on-decision",
    "analyzed",
    "specification-proposed",
    "specified",
    "decomposed",
    "declaring",
    "declared",
    "implementing",
    "implemented",
    "verifying",
    "converged",
    "archived",
    "rejected",
    "duplicate",
    "superseded",
    "not-reproduced",
}

# The human closes a Change that will not converge from any status before `converged`
# (`deltafuse decide <change-dir> --close --status rejected|superseded`, owner decision R8):
# a Change past Specify could be closed with no status at all, yet it blocked `init --force`.
_HUMAN_CLOSE = {"rejected", "superseded"}

ALLOWED_CHANGE_TRANSITIONS: dict[str, set[str]] = {
    "normalized": {"analyzing", "duplicate"} | _HUMAN_CLOSE,
    "analyzing": {"blocked-on-decision", "analyzed", "duplicate", "not-reproduced"} | _HUMAN_CLOSE,
    "blocked-on-decision": {"analyzing"} | _HUMAN_CLOSE,
    # decomposed: the bugfix path with the spec unchanged - the queue sends a
    # bugfix from analyzed to decompose, GATE_ALLOWED_FROM and the receipt
    # chain already allowed it, and the specified gate needs a spec-delta a
    # bugfix does not write. Without it every bugfix Change stopped at
    # `advance --gate decomposed` (found 2026-09-22 by a Core-only walk).
    # duplicate: the human closes a Change whose analysis is done (owner, 2026-11-16).
    "analyzed": {"specification-proposed", "specified", "decomposed", "duplicate"} | _HUMAN_CLOSE,
    "specification-proposed": {"specified", "analyzed"} | _HUMAN_CLOSE,  # analyzed: DF3-004 spec rejection loop
    # analyzed, from `specified` on: the human rejects the specification already accepted
    # (`decide --spec --status rejected`, owner decision R8).
    "specified": {"decomposed", "analyzed"} | _HUMAN_CLOSE,
    "decomposed": {"declaring", "analyzed", "not-reproduced"} | _HUMAN_CLOSE,
    "declaring": {"declared", "not-reproduced", "analyzed"} | _HUMAN_CLOSE,
    # not-reproduced, through Implement: every task turned out closed - its Red already-green
    # and superseded, or cancelled - so nothing is left to implement (the no-op path, FL-4).
    "declared": {"implementing", "analyzed", "not-reproduced"} | _HUMAN_CLOSE,
    "implementing": {"implemented", "analyzed", "not-reproduced"} | _HUMAN_CLOSE,
    # declared, from `implemented` on: the human reopens a task blocked after the gate (FL-8).
    "implemented": {"verifying", "analyzed", "declared", "not-reproduced"} | _HUMAN_CLOSE,
    "verifying": {"converged", "analyzing", "not-reproduced", "analyzed", "declared"} | _HUMAN_CLOSE,
    "converged": {"archived"},
    "archived": set(),
    "rejected": set(),
    "duplicate": set(),
    "superseded": set(),
    "not-reproduced": set(),
}


def can_transition(from_status: str, to_status: str) -> bool:
    """Checks if a transition between two Change lifecycle statuses is canonically allowed."""
    return to_status in ALLOWED_CHANGE_TRANSITIONS.get(from_status, set())


def find_repo_root(start_path: Path) -> Path:
    """Finds repository root by searching upward for .deltafuse or docs directory."""
    cur = start_path.resolve()
    if cur.is_file():
        cur = cur.parent
    while cur != cur.parent:
        if (cur / "change.yaml").is_file():
            cur = cur.parent
            continue
        if (cur / ".deltafuse").is_dir() or ((cur / "docs").is_dir() and cur.name != "docs"):
            return cur
        cur = cur.parent
    resolved = start_path.resolve()
    if "docs" in resolved.parts:
        idx = resolved.parts.index("docs")
        return Path(*resolved.parts[:idx])
    return start_path.parent


CONTRACT_VERSION = 3


def product_pin_errors(product_root: Path | str) -> list[str]:
    """Why this Core may not move the product's Changes (audit 2026-11, FL-11, FW-10).

    One check for the gates, `state`, `evidence`, `next`, the hook and `deltafuse leash`: it lives
    in `lock.product_pin_errors`; this name stays for the callers that import it from here.

    The human's `decide` is left out on purpose: the upgrade guard asks for the active Changes
    to be closed first, so closing one cannot wait for the upgrade.
    """
    from deltafuse.core.lock import product_pin_errors as pinned

    return pinned(product_root)


def _contract_version_errors(change_path: Path) -> list[str]:
    """DF3-008: unknown or partial versions stop with exact diagnostics.

    v2's statuses (`targeting`, `target-confirmed`) are refused by the v3 schemas' status enums.
    A text search for those words here never ran - its pattern held backspace bytes where `\\b`
    was meant - and, fixed, it would have refused prose that merely says "targeting"
    (codebase audit 2026-10-21); it is gone.
    """
    errors: list[str] = []
    try:
        data = yaml.safe_load((change_path / "change.yaml").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a missing or broken change.yaml is reported elsewhere
        data = None
    version = data.get("schema_version") if isinstance(data, dict) else None
    if version is not None and version != CONTRACT_VERSION:
        errors.append(
            f"change.yaml: schema_version {version!r} is not supported by this "
            f"Core (v{CONTRACT_VERSION}); migrate the artifact manually — no "
            "automatic conversion is performed"
        )
    return errors


def validate_change_package(
    change_dir: Path | str,
    registry: SchemaRegistry | None = None,
) -> list[str]:
    return _validate_package(change_dir, registry)[0]


def _validate_package(
    change_dir: Path | str, registry: SchemaRegistry | None, *, judge_runs: bool = True
) -> tuple[list[str], tuple[str, list[str]] | None]:
    """The package's errors, and its route as load_change_route read it (None when the
    package was refused before the route was read).

    ``judge_runs=False`` (the gate table, core/gates.py) leaves out what a run's record says about
    the run - its result, exit code, tests, suite and tree: the requirements that own those facts
    (`declared.red`, `implemented.green`, `.regression`, `.current`, `converged.run`) judge them in
    their own order."""
    if registry is None:
        registry = SchemaRegistry()

    change_path = Path(change_dir).resolve()
    errors: list[str] = []

    if not change_path.is_dir():
        return [f"Change package directory not found: {change_path}"], None

    # DF3-008: fail-closed contract version and legacy-vocabulary checks.
    version_errors = _contract_version_errors(change_path)
    if version_errors:
        return version_errors, None

    repo_root = find_repo_root(change_path)
    spec_dir_exists = (repo_root / "docs" / "spec").is_dir()
    draft_specs = draft_spec_files(repo_root)

    def spec_ref_errors(label: str, srefs: Any, *, delta: bool = False) -> Iterator[str]:
        """The spec_refs (or a spec delta's added/modified) that do not resolve."""
        if not spec_dir_exists:
            yield f"{label}: Specification root directory 'docs/spec' not found"
            return
        for sref in srefs:
            if delta and not isinstance(sref, str):
                yield f"{label}: added/modified entries must be strings"
            elif delta and not spec_ref_is_under_docs_spec(sref, repo_root):
                yield f"{label}: '{sref}' must resolve under docs/spec/"
            elif s_err := validate_spec_ref(sref, repo_root, drafts=draft_specs):
                yield f"{label}: {s_err}"

    change_id: str | None = None
    change_status: str | None = None

    # 1. Validate change.yaml
    change_file = change_path / "change.yaml"
    if not change_file.is_file():
        errors.append("Missing required change.yaml in Change directory")
    else:
        try:
            change_data = yaml.safe_load(change_file.read_text(encoding="utf-8"))
            errs = registry.validate("change", change_data)
            errors.extend(f"change.yaml: {e}" for e in errs)
            if isinstance(change_data, dict):
                change_id = change_data.get("id")
                change_status = change_data.get("status")
                if change_status and change_status not in VALID_CHANGE_STATUSES:
                    errors.append(f"change.yaml: invalid status '{change_status}'")

                # Lock hash verification (P7.3)
                lock_file = repo_root / ".deltafuse" / "lock.yaml"
                if lock_file.is_file():
                    try:
                        lock_data = yaml.safe_load(lock_file.read_text(encoding="utf-8"))
                        if isinstance(lock_data, dict):
                            expected_hash = lock_data.get("framework", {}).get("content_hash")
                            change_fw = change_data.get("framework")
                            if expected_hash and isinstance(change_fw, dict):
                                change_hash = change_fw.get("content_hash")
                                if change_hash and change_hash != expected_hash:
                                    errors.append(
                                        f"Framework content hash mismatch: change.yaml has '{change_hash}' but .deltafuse/lock.yaml has '{expected_hash}'"
                                    )
                    except Exception:
                        pass

                # Status vs Artifacts consistency check (P1 / T5)
                has_tasks = (change_path / "tasks").is_dir() and any((change_path / "tasks").glob("*.md"))
                has_evidence = (change_path / "evidence").is_dir() and any((change_path / "evidence").rglob("*.yaml"))

                if change_status == "normalized" and (has_tasks or has_evidence):
                    errors.append(
                        "Status mismatch: change.yaml has status 'normalized' but package already contains decomposed tasks or evidence"
                    )
                elif change_status == "decomposed" and not has_tasks:
                    errors.append(
                        "Status mismatch: change.yaml has status 'decomposed' but no task files exist in tasks/"
                    )
        except Exception as ex:
            errors.append(f"change.yaml parsing error: {ex}{yaml_error_hint(ex)}")

    route, route_errs = loaded_route = load_change_route(change_path)
    errors.extend(route_errs)

    # 1b. Validate request.md presence (P7.5)
    request_file = change_path / "request.md"
    if not request_file.is_file():
        errors.append("Missing required request.md in Change directory")

    # 2. Validate routing.yaml if present
    routing_file = change_path / "routing.yaml"
    if routing_file.is_file():
        try:
            routing_data = yaml.safe_load(routing_file.read_text(encoding="utf-8"))
            errs = registry.validate("routing", routing_data)
            errors.extend(f"routing.yaml: {e}" for e in errs)
            if any("claims" in e for e in errs):
                errors.append(
                    "routing.yaml: "
                    + registry.shape_hint("routing", ("claims", "*"), noun="keys for each claim")
                )
        except Exception as ex:
            errors.append(f"routing.yaml parsing error: {ex}{yaml_error_hint(ex)}")

    # 3. Validate coverage.yaml if present
    coverage_file = change_path / "coverage.yaml"
    if coverage_file.is_file():
        try:
            cov_data = yaml.safe_load(coverage_file.read_text(encoding="utf-8"))
            errs = registry.validate("coverage", cov_data)
            errors.extend(f"coverage.yaml: {e}" for e in errs)

            req_file = change_path / "request.md"
            if req_file.is_file():
                req_claims = extract_claims_from_request(req_file.read_text(encoding="utf-8"))
                cov_errs = validate_coverage_completeness(req_claims, cov_data)
                errors.extend(f"coverage.yaml: {e}" for e in cov_errs)
        except Exception as ex:
            errors.append(f"coverage.yaml error: {ex}{yaml_error_hint(ex)}")

    # 4. Validate slices/
    slices_dir = change_path / "slices"
    if slices_dir.is_dir():
        for slice_file in slices_dir.glob("*.md"):
            try:
                meta, _ = parse_frontmatter(slice_file.read_text(encoding="utf-8"))
                errs = registry.validate("slice", meta)
                errors.extend(f"{slice_file.name}: {e}" for e in errs)
                if errs:
                    errors.append(f"{slice_file.name}: {registry.shape_hint('slice')}")

                # Check spec_refs anchors and context budget (N10, P7.6)
                if isinstance(meta, dict):
                    srefs = meta.get("spec_refs", [])
                    if srefs:
                        errors.extend(spec_ref_errors(slice_file.name, srefs))

                    context_budget = meta.get("context_budget")
                    if context_budget and isinstance(context_budget, dict):
                        ref_files = []
                        for sref in srefs:
                            sp_rel = sref.split("#")[0]
                            ref_files.append(repo_root / sp_rel)
                        b_errs = validate_context_budget(
                            context_budget, ref_files, repo_root=repo_root
                        )
                        errors.extend(f"{slice_file.name}: {be}" for be in b_errs)
            except Exception as ex:
                errors.append(f"{slice_file.name} frontmatter error: {ex}")

    # 5. Validate tasks/ and DAG
    tasks_dir = change_path / "tasks"
    existing_task_ids: set[str] = set()
    if tasks_dir.is_dir():
        task_graph: dict[str, list[str]] = {}
        for task_file in tasks_dir.glob("*.md"):
            try:
                meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
                errs = registry.validate("task", meta)
                errors.extend(f"{task_file.name}: {e}" for e in errs)
                if errs:
                    errors.append(f"{task_file.name}: {registry.shape_hint('task')}")
                if isinstance(meta, dict):
                    task_id = meta.get("id")
                    if task_id:
                        existing_task_ids.add(task_id)
                        task_graph[task_id] = meta.get("depends_on", [])
                    existing_task_ids.add(task_file.stem)

                    # Validate spec_refs anchors (P4 / T7, N10)
                    srefs = meta.get("spec_refs", [])
                    if srefs:
                        errors.extend(spec_ref_errors(task_file.name, srefs))

                    # Validate design_ref (P3)
                    design_ref = meta.get("design_ref")
                    if design_ref:
                        d_errs = validate_decision_ref(design_ref, repo_root)
                        errors.extend(f"{task_file.name}: {de}" for de in d_errs)

                    allowed = meta.get("allowed_paths") or []
                    forbidden = meta.get("forbidden_paths") or []
                    if not isinstance(allowed, list):
                        allowed = []
                    if not isinstance(forbidden, list):
                        forbidden = []
                    errors.extend(
                        f"{task_file.name}: {e}"
                        for e in validate_paths_against_globs(
                            [p for p in allowed if isinstance(p, str)],
                            task_write_globs(route, repo_root),
                            label="allowed_paths",
                        )
                    )
                    if route in {"docs", "ops"}:
                        for apath in allowed:
                            if isinstance(apath, str) and is_product_code_path(apath, repo_root):
                                errors.append(
                                    f"{task_file.name}: {route} route must not list "
                                    f"{' or '.join(code_write_globs(repo_root))} in allowed_paths "
                                    f"('{apath}')"
                                )
                    for apath in allowed:
                        if isinstance(apath, str) and path_is_listed(apath, forbidden):
                            errors.append(
                                f"{task_file.name}: allowed_paths '{apath}' is also in forbidden_paths"
                            )
                    # On a code route a task proves itself through tests: declare
                    # writes the Red test under tests/**. Forbidding it made declare
                    # impossible, and it surfaced only at the declaring gate, where
                    # the task file is outside the envelope and the Worker cannot
                    # fix it (q0 run 20260921T081038Z). Refuse it here, where
                    # decompose still can.
                    if route not in {"docs", "ops"}:
                        for probe in ("tests/test_probe.py", "tests/unit/test_probe.py"):
                            if path_is_listed(probe, [p for p in forbidden if isinstance(p, str)]):
                                errors.append(
                                    f"{task_file.name}: forbidden_paths covers tests/**, which "
                                    "declare must write for the Red test; remove it from "
                                    "forbidden_paths"
                                )
                                break

                    context_budget = meta.get("context_budget")
                    if not context_budget or not isinstance(context_budget, dict):
                        errors.append(
                            f"{task_file.name}: context_budget is required "
                            "(max_tokens/max_files) for Declare and Implement"
                        )
                    else:
                        # The product's ceiling, not the Worker's own field (audit 2026-11-16,
                        # df-evidence #11).
                        b_errs = validate_task_context_budget(
                            product_task_budget(repo_root),
                            srefs if isinstance(srefs, list) else [],
                            allowed,
                            repo_root,
                        )
                        errors.extend(f"{task_file.name}: {be}" for be in b_errs)
            except Exception as ex:
                errors.append(f"{task_file.name} frontmatter error: {ex}")

        if task_graph:
            try:
                topological_sort(task_graph)
            except DependencyCycleError as cyc:
                errors.append(f"Task DAG cycle error: {cyc}")

    # 6. Validate spec-delta.md if present
    spec_delta_file = change_path / "spec-delta.md"
    if spec_delta_file.is_file():
        try:
            meta, _ = parse_frontmatter(spec_delta_file.read_text(encoding="utf-8"))
            errs = registry.validate("spec-delta", meta)
            errors.extend(f"spec-delta.md: {e}" for e in errs)
            if errs:
                errors.append(f"spec-delta.md: {registry.shape_hint('spec-delta')}")
            if isinstance(meta, dict):
                added_mod = list(meta.get("added") or []) + list(meta.get("modified") or [])
                if added_mod:
                    errors.extend(spec_ref_errors("spec-delta.md", added_mod, delta=True))
        except Exception as ex:
            errors.append(f"spec-delta.md frontmatter error: {ex}")
            errors.append(
                "spec-delta.md: the file starts with a '---' line, then the frontmatter, "
                f"then '---'; {registry.shape_hint('spec-delta')}"
            )

    # 7. Validate evidence/ (Semantic Validation - P0 / T1, T2, T4)
    evidence_dir = change_path / "evidence"
    if evidence_dir.is_dir():
        from deltafuse.core.evidence import evidence_stamp_error

        current: str | None = None  # the tree's revision, computed once
        for ev_file in evidence_dir.rglob("*.yaml"):
            rel_ev = ev_file.relative_to(change_path)
            try:
                ev_data = yaml.safe_load(ev_file.read_text(encoding="utf-8"))
                errs = registry.validate("evidence", ev_data)
                errors.extend(f"{rel_ev}: {e}" for e in errs)

                if not isinstance(ev_data, dict):
                    continue

                stamp_err = evidence_stamp_error(ev_data, repo_root)
                if stamp_err:
                    errors.append(f"{rel_ev}: {stamp_err}")
                # Audit 2026-11-16 (df-gates #2, df-evidence #6): the record is written even when
                # `deltafuse evidence` refused its command, so the gate asks again whether the
                # runner was authorized and whether it is one that reports the tests it ran.
                errors.extend(f"{rel_ev}: {e}" for e in _runner_errors(ev_data, route, repo_root))

                rel_path = ev_file.relative_to(evidence_dir)
                parent_phase_dir = rel_path.parts[0] if len(rel_path.parts) > 1 else None

                phase = ev_data.get("phase")
                result = ev_data.get("result")
                exit_code = ev_data.get("exit_code")
                ev_task = ev_data.get("task")
                ev_change = ev_data.get("change")

                # Cross-check Change ID
                if ev_change and change_id and ev_change != change_id:
                    errors.append(
                        f"{rel_ev}: change id mismatch (evidence has '{ev_change}', expected '{change_id}')"
                    )

                # Cross-check Task ID (T4)
                if ev_task:
                    if ev_task not in existing_task_ids:
                        errors.append(f"{rel_ev}: references nonexistent task '{ev_task}'")
                elif phase in {"red", "green", "regression"}:
                    errors.append(f"{rel_ev}: missing required 'task' field for phase '{phase}'")

                # Phase directory alignment (T1)
                if parent_phase_dir in {"red", "green", "regression", "verification"}:
                    if phase != parent_phase_dir:
                        errors.append(
                            f"{rel_ev}: phase mismatch (file in '{parent_phase_dir}/' has phase '{phase}')"
                        )

                if not judge_runs:
                    continue
                # Phase-specific result & exit_code rules (T2)
                if phase == "red":
                    errors.extend(f"{rel_ev}: {e}" for e in _red_record_rules(ev_data, route, repo_root))
                elif phase in {"green", "regression"}:
                    if result != "passed":
                        errors.append(
                            f"{rel_ev}: {phase} evidence must have result 'passed' (got '{result}')"
                        )
                    if exit_code != 0:
                        errors.append(
                            f"{rel_ev}: {phase} evidence must have exit_code 0 (got {exit_code})"
                        )
                elif phase == "verification":
                    if exit_code != 0:
                        errors.append(
                            f"{rel_ev}: verification evidence must have exit_code 0 (got {exit_code})"
                        )
                if phase in {"green", "regression", "verification"} and route == "code":
                    # The record is written even when `deltafuse evidence` refused it,
                    # so the gate asks again whether the run ran any test.
                    errors.extend(_ran_no_test(ev_data, f"{rel_ev}: {phase}"))
                if phase in {"regression", "verification"} and route == "code":
                    # Audit 2026-11-16 (df-evidence #4): a failing test with exit 0 (`-fn`, an
                    # exitstatus hook) or a run narrowed to part of the suite is no regression.
                    errors.extend(
                        f"{rel_ev}: {e}"
                        for e in suite_errors(phase, ev_data.get("command"), ev_data.get("tests"), repo_root)
                    )

                if phase in {"green", "regression", "verification"}:
                    recorded = ev_data.get("base_revision")
                    if current is None:
                        current = manifest_module.base_revision(repo_root)
                    if not recorded:
                        errors.append(
                            f"{rel_ev}: missing base_revision; Green/regression/verification "
                            f"must stamp the content hash of {product_layout(repo_root).describe()}"
                        )
                    elif recorded != current:
                        rerun = (
                            f"deltafuse evidence <change> --phase {phase} --task {ev_file.stem}"
                            if phase != "verification"
                            else "deltafuse evidence <change> --phase verification"
                        )
                        errors.append(
                            f"{rel_ev}: stale evidence: base_revision '{recorded}' does not "
                            f"match the current tree '{current}' of {product_layout(repo_root).describe()}; "
                            f"a later change moved the tree - re-run it on the current tree: {rerun}"
                        )
            except Exception as ex:
                errors.append(f"{rel_ev} parsing error: {ex}")

    return errors, loaded_route


def _red_record_rules(ev_data: dict[str, Any], route: str, repo_root: Path) -> list[str]:
    """What makes a Red record's own content evidence: its result, exit code and category."""
    errors: list[str] = []
    result = ev_data.get("result")
    exit_code = ev_data.get("exit_code")
    if result not in {"expected-failure", "not-reproduced", "already-green"}:
        errors.append(
            "red evidence must have result "
            f"'expected-failure', 'not-reproduced', or 'already-green' (got '{result}')"
        )
    if result == "already-green":
        if exit_code != 0:
            errors.append(f"already-green evidence must have exit_code 0 (got {exit_code})")
    elif exit_code == 0 and result != "not-reproduced":
        errors.append("red evidence must have non-zero exit_code (got 0)")
    if result == "expected-failure" and route == "code":
        category = ev_data.get("failure_category")
        if category != "behavioral-mismatch":
            errors.append(
                "red expected-failure must have failure_category 'behavioral-mismatch' "
                f"(got '{category}')" + _red_category_hint(ev_data)
            )
        changed = ev_data.get("changed_paths") or []
        if isinstance(changed, list):
            errors.extend(scan_changed_paths_for_private_test_access(repo_root, changed))
    return errors


def declared_red_errors(change_path: Path, task_id: str, repo_root: Path) -> list[str]:
    """Why a task may not be `declared` yet: it has no Red record the gate would accept.

    Audit 3 (A-13, O5): `deltafuse state --task --status declared` asked only whether the move
    was in the table. A task was set `declared` with no Red, or right after `deltafuse evidence`
    refused its Red; from `declared` (a reopened task's, once the Change has left Declare) Red is
    not taken again, so only the human's cancel got the task out. Declared now means what the
    declaring gate reads it to mean: an authentic Red record of this task - a behavioural failure,
    or an already-green run - stamped by the Core and inside the Declare contract.
    """
    from deltafuse.core.evidence import evidence_stamp_error

    rel = f"evidence/red/{task_id}.yaml"
    red_file = Path(change_path) / rel
    record = _load_mapping(red_file)
    record_red = (
        f"record Red with `deltafuse evidence {Path(change_path).as_posix()} --phase red --task {task_id} "
        "-- <test command>` until the Core calls it authentic, then set the task declared"
    )
    if record is None:
        return [f"task {task_id} cannot be declared: it has no Red record ({rel}); {record_red}"]
    route = load_change_route(change_path)[0] or "code"
    errors: list[str] = []
    stamp = evidence_stamp_error(record, repo_root)
    if stamp:
        errors.append(stamp)
    if record.get("phase") != "red" or record.get("task") != task_id:
        errors.append(f"the record is not a Red of {task_id}")
    errors.extend(_runner_errors(record, route, repo_root))
    errors.extend(_red_record_rules(record, route, repo_root))
    errors.extend(
        _validate_evidence_changed_paths_contract(change_path, "red", route=route, only_file=red_file.name)
    )
    if not errors:
        return []
    return [f"task {task_id} cannot be declared: its Red record is not authentic - {'; '.join(errors)}; {record_red}"]


def _runner_errors(record: dict[str, Any], route: str, repo_root: Path) -> list[str]:
    """Why a record's command could not have been evidence: an unauthorized runner, or a bare
    interpreter on a product whose tests run under a runner that reports them."""
    from deltafuse.core.runners import report_less_runner_error, runner_is_authorized
    from deltafuse.core.test_reports import _command_argv

    argv = _command_argv(record.get("command"))
    errors: list[str] = []
    if not runner_is_authorized(argv, route=route, product_root=repo_root):
        errors.append(
            f"command {argv[:3]} is not an authorized runner for route '{route}', so the record is "
            "not evidence; record it again with the product's test runner (workflow.test_commands)"
        )
    report_less = report_less_runner_error(argv, route=route, product_root=repo_root)
    if report_less:
        errors.append(report_less)
    return errors


def _load_mapping(path: Path) -> dict[str, Any] | None:
    """A YAML record as a mapping; None when it is missing, unreadable or not a mapping."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _load_record(path: Path) -> dict[str, Any]:
    return _load_mapping(path) or {}


def _record_test_list(data: dict[str, Any], outcome: str) -> list[str]:
    tests = data.get("tests") if isinstance(data.get("tests"), dict) else {}
    return [str(t) for t in tests.get(outcome) or []]


def _record_tests(data: dict[str, Any], outcome: str) -> set[str]:
    return set(_record_test_list(data, outcome))


def _frontmatter(path: Path) -> dict[str, Any] | None:
    """A Markdown artifact's frontmatter; None when it cannot be read or is not a mapping."""
    try:
        meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - an unreadable artifact is the validator's finding
        return None
    return meta if isinstance(meta, dict) else None


def _frontmatters(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    """(file, frontmatter) of every readable `*.md` in *folder*, in glob order."""
    return [(f, meta) for f in folder.glob("*.md") if (meta := _frontmatter(f)) is not None]


def _iter_slice_frontmatter(change_path: Path) -> list[tuple[str, dict[str, Any]]]:
    return [(f.name, meta) for f, meta in _frontmatters(change_path / "slices")]


def _validate_specified_live_spec(
    change_path: Path,
    repo_root: Path,
    change_status: str | None,
    spec_delta_file: Path,
    registry: SchemaRegistry,
) -> list[str]:
    """RM-010: specified requires live docs/spec files, a valid catalog, and exact none-refs."""
    errors: list[str] = []
    allowed_status = {"specified", "specification-proposed"}
    if change_status is not None and change_status not in allowed_status:
        errors.append(
            "Gate specified: change.yaml status must be 'specified' or "
            f"'specification-proposed' (got {change_status!r})"
        )

    catalog, catalog_load_errs = load_capability_catalog(repo_root)
    errors.extend(f"Gate specified: {e}" for e in catalog_load_errs)
    catalog_schema_ok = False
    if catalog is not None:
        catalog_schema_errs = registry.validate("capability", catalog)
        errors.extend(
            f"Gate specified: docs/spec/_capabilities.yaml: {e}" for e in catalog_schema_errs
        )
        catalog_schema_ok = not catalog_schema_errs

    added: list[str] = []
    modified: list[str] = []
    if spec_delta_file.is_file():
        try:
            meta, _ = parse_frontmatter(spec_delta_file.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                added = [s for s in (meta.get("added") or []) if isinstance(s, str)]
                modified = [s for s in (meta.get("modified") or []) if isinstance(s, str)]
        except Exception as ex:
            errors.append(f"Gate specified: spec-delta.md frontmatter error: {ex}")

    slices = _iter_slice_frontmatter(change_path)
    primary_caps_str: list[str] = []
    for _, meta in slices:
        cap = meta.get("primary_capability")
        if isinstance(cap, str):
            primary_caps_str.append(cap)

    if catalog is not None and catalog_schema_ok:
        errors.extend(
            f"Gate specified: {e}"
            for e in validate_catalog_capability_specs(
                catalog, repo_root, primary_caps_str
            )
        )

    live_ops = added + modified
    if live_ops:
        errors.extend(spec_delta_outside_slice_files(change_path, repo_root))
    if not live_ops:
        if not slices:
            errors.append(
                "Gate specified: requirement_delta none requires slices with exact existing spec_refs"
            )
        for slice_name, meta in slices:
            srefs = meta.get("spec_refs") or []
            if not isinstance(srefs, list) or not srefs:
                errors.append(
                    f"Gate specified: {slice_name} has no spec_refs; "
                    "unchanged specification must cite existing anchors"
                )
                continue
            for sref in srefs:
                if not isinstance(sref, str) or "#" not in sref:
                    errors.append(
                        f"Gate specified: {slice_name} spec_ref {sref!r} must include "
                        "an existing anchor"
                    )
                    continue
                s_err = validate_spec_ref(sref, repo_root)
                if s_err:
                    errors.append(f"Gate specified: {slice_name}: {s_err}")

    return errors


def _task_frontmatter_by_id(change_path: Path) -> dict[str, dict[str, Any]]:
    return {
        meta["id"]: meta
        for _, meta in _frontmatters(change_path / "tasks")
        if isinstance(meta.get("id"), str)
    }


_TASKS_CLOSED = frozenset({"cancelled", "superseded"})
_TASKS_IMPLEMENTED = frozenset({"implemented", "verified"})
# Statuses whose Red is taken and its oracle frozen. A `declared` task may still retake Red
# while the Change is in Declare: ref-m02-340 (2026-10-05) needed to, once this guard also
# covered that phase - nothing has consumed the oracle yet.
RED_TAKEN_STATUSES = frozenset({"declared", "implementing"}) | _TASKS_IMPLEMENTED


def closed_task_errors(change_path: Path, repo_root: Path, change_id: str) -> list[str]:
    """Why a `cancelled` or `superseded` task is not closed by the one who may close it (FL-3).

    Every gate skips a closed task - no Red, no Green, no regression is asked of it - so the
    status itself was the proof, and a status written by hand dropped the task: the Change
    converged and archived without it. `cancelled` is the human's verdict, the latest
    `decide --task` receipt of this Change for the task. `superseded` is the Core's write through
    `deltafuse state`, given only while the task's Red is already-green and it changes no
    requirement; both the receipt and that condition are asked again here.
    """
    from deltafuse.core.transitions import change_records, supersede_errors, task_verdict

    tasks = _task_frontmatter_by_id(change_path)
    if not any(meta.get("status") in _TASKS_CLOSED for meta in tasks.values()):
        return []
    moves: dict[str, Any] = {}
    for row in change_records(change_path):
        act = row.get("act") or {}
        if row.get("kind") == "state" and act.get("artifact") == "task":
            moves[str(act.get("id"))] = act.get("to")
    errors: list[str] = []
    for task_id, meta in sorted(tasks.items()):
        status = meta.get("status")
        if status == "cancelled" and task_verdict(change_path, task_id) != "cancelled":
            errors.append(
                f"task {task_id} is 'cancelled', but the human did not cancel it: no `deltafuse decide "
                f"<change-dir> --task {task_id} --status cancelled` verdict is its latest. A status set by "
                "hand drops what the task promised - restore it, or ask the human"
            )
        elif status == "superseded":
            if moves.get(task_id) != "superseded":
                errors.append(
                    f"task {task_id} is 'superseded', but not by `deltafuse state <change-dir> --task "
                    f"{task_id} --status superseded` (the Core's last write of it is "
                    f"{moves.get(task_id)!r}). A status set by hand drops what the task promised - restore it"
                )
            else:
                errors.extend(
                    f"task {task_id} is 'superseded', which no longer holds: {why}"
                    for why in supersede_errors(change_path, task_id, meta)
                )
    return errors


def _tasks_behind_gate(
    change_path: Path, gate: str, reached: set[str], phases: tuple[str, ...]
) -> list[str]:
    """Every live task must have reached `reached` with its own evidence.

    The declaring and implemented gates asked for any evidence file at all. In
    q0 run 20260921T130115Z the declaring gate closed with one task of three
    declared - the other two could no longer be declared - and
    `check-gate implemented` read "passed" with two tasks still pending.
    """
    command = {"declaring": "declared", "implemented": "implemented"}[gate]
    errors: list[str] = []
    for task_id, meta in sorted(_task_frontmatter_by_id(change_path).items()):
        status = meta.get("status")
        if status in _TASKS_CLOSED:
            continue
        if status not in reached:
            errors.append(
                f"Gate {gate}: task {task_id} is '{status}'; every task must be "
                f"{command} first (deltafuse state <change> --task {task_id} --status {command})"
            )
        for phase in phases:
            if not (change_path / "evidence" / phase / f"{task_id}.yaml").is_file():
                errors.append(
                    f"Gate {gate}: task {task_id} has no {phase} evidence "
                    f"(evidence/{phase}/{task_id}.yaml)"
                )
    return errors


VERIFICATION_OUTCOMES = (
    "converged",
    "tasks-missing",
    "spec-gap",
    "test-gap",
    "scope-drift",
    "decision-gap",
    "not-reproduced",
)

_OUTCOME_LINE = re.compile(
    r"^[ \t]*[-*]?[ \t]*\**Outcome\**[ \t]*:[ \t]*(?P<value>.+?)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _outcome_lines(text: str) -> list[str]:
    """The value of every `Outcome:` line, as written (backticks stripped)."""
    return [m.group("value").strip().strip("`").strip() for m in _OUTCOME_LINE.finditer(text)]


def recorded_outcomes(change_path: Path) -> list[str]:
    """Every outcome verification.md records, lower-cased, in file order; empty when unreadable.

    FL-7: the first `Outcome:` line alone was read, so a file with `- Outcome: converged` under
    one claim and `- Outcome: spec-gap ... Do not converge` as its overall verdict closed the
    `converged` gate. All of them are read; the readers below agree on what several mean.
    """
    try:
        text = (Path(change_path) / "verification.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [value.lower() for value in _outcome_lines(text)]


def verification_verdict(change_path: Path) -> str | None:
    """The one verdict verification.md stands for: the outcome every line agrees on, else the
    first one that is not `converged` - a gap anywhere in the file is the file's verdict."""
    outcomes = recorded_outcomes(change_path)
    if not outcomes:
        return None
    return next((value for value in outcomes if value != "converged"), "converged")


def verification_gap(change_path: Path) -> str | None:
    """The gap verification.md records (any outcome but `converged`), or None."""
    for outcome in recorded_outcomes(change_path):
        if outcome in VERIFICATION_OUTCOMES and outcome not in {"converged", "not-reproduced"}:
            return outcome
    return None


def _verification_outcome_errors(ver_file: Path) -> list[str]:
    """Read the verdict Verify wrote, not merely that it wrote a file.

    verification.md is hand-written prose that structural_kind excludes, so it
    has no schema and the converged gate asked only `.is_file()`: a file
    recording "test-gap ... Do not converge" closed the very gate it was telling
    the Core not to close. The vocabulary and the `- Outcome:` line are the
    shipped template's and verify/SKILL.md's.
    """
    try:
        text = ver_file.read_text(encoding="utf-8", errors="replace")
    except OSError as ex:
        return [f"Gate converged: verification.md cannot be read: {ex}"]
    written = _outcome_lines(text)
    if not written:
        return [
            "Gate converged: verification.md records no outcome; add a line "
            "`- Outcome: <verdict>` where <verdict> is exactly one of "
            + ", ".join(VERIFICATION_OUTCOMES)
        ]
    for raw in written:
        if raw.lower() not in VERIFICATION_OUTCOMES:
            return [
                f"Gate converged: verification.md outcome {raw[:80]!r} is not one of "
                + ", ".join(VERIFICATION_OUTCOMES)
                + "; the template's placeholder line is not a verdict - replace it"
            ]
    outcomes = [raw.lower() for raw in written]
    gaps = [value for value in outcomes if value != "converged"]
    if gaps and len(set(outcomes)) > 1:
        # FL-7: `converged` on an earlier line does not outvote a gap further down.
        return [
            f"Gate converged: verification.md records several outcomes ({', '.join(dict.fromkeys(outcomes))}); "
            f"the gap '{gaps[0]}' among them means Verify did not converge this Change. The file holds "
            "exactly one verdict: fix what the gap names, then write the verification again"
        ]
    if gaps:
        return [
            f"Gate converged: verification.md records the gap '{gaps[0]}', so Verify did not "
            "converge this Change; a gap stops here and is not repaired silently - fix what "
            "the gap names, then write the verification again"
        ]
    return []


def frozen_oracle_errors(red_file: Path, repo_root: Path, label: str) -> list[str]:
    """The oracle Red was taken against is frozen; Implement may add tests, not change it.

    Green was matched to Red by test *name* alone, so rewriting the assertion
    during Implement produced an authentic Green and an authentic regression
    over a product nobody had changed. A record with `red_oracle_tests` froze
    the tests Red saw fail (core/oracle.py); one with only `red_oracle` froze
    the declared files whole and is checked that way. A record with neither was
    written before the freeze existed, or declared no test file, and has
    nothing to compare against.
    """
    from deltafuse.core.hasher import compute_red_oracle_digest, oracle_paths
    from deltafuse.core.oracle import red_oracle_changes

    red = _load_record(red_file)
    paths = [p for p in (red.get("changed_paths") or []) if isinstance(p, str)]
    per_test = red.get("red_oracle_tests")
    if isinstance(per_test, dict):
        changes = red_oracle_changes(repo_root, per_test)
        if not changes:
            return []
        what = "; ".join(changes)
    else:
        recorded = red.get("red_oracle")
        if not isinstance(recorded, str) or not recorded:
            return []
        if compute_red_oracle_digest(repo_root, paths) == recorded:
            return []
        frozen = oracle_paths(paths, repo_root)
        what = f"{', '.join(frozen) or 'the declared test files'} changed after Declare"
    return [
        f"the frozen Red oracle behind {label} no longer matches what Red recorded - "
        f"{what}. "
        "Implement may add tests but must not edit the one Red was taken against: rewriting the "
        "oracle so it passes leaves the product unchanged and proves nothing. Restore the "
        "declared test; if the oracle itself is wrong, record Green against it as declared, mark "
        "the task blocked (`deltafuse state <change-dir> --task <task-id> --status blocked`), say "
        "why and stop - the human reopens it for Declare (Red is not taken in Implement)"
    ]


def isolation_errors(red_file: Path, green_file: Path, label: str) -> list[str]:
    """The frozen tests must pass on their own, not only inside the Worker's run.

    The freeze holds the oracle's source fixed, but a new test in the same file
    can still change what it sees at run time - patch the product module, fill
    a cache - and a command-line option can load a plugin that does. So Green
    also runs the frozen tests alone (evidence `oracle_isolation`), and a Green
    whose runner reported tests but carries no isolated run was not recorded
    by this Core, or skipped it.
    """
    from deltafuse.core.oracle import frozen_test_ids

    red = _load_record(red_file)
    green = _load_record(green_file)
    frozen = red.get("red_oracle_tests")
    if not isinstance(frozen, dict) or frozen.get("version") is None:
        return []
    if not frozen_test_ids(frozen, _record_test_list(red, "failed")):
        return []
    isolation = green.get("oracle_isolation")
    if not isinstance(isolation, dict):
        if isinstance(green.get("tests"), dict) and green.get("exit_code") == 0:
            return [
                f"{label} has no isolated run of the frozen Red tests: record Green again with "
                "`deltafuse evidence --phase green`, which runs them on their own"
            ]
        return []
    not_passing = [str(t) for t in isolation.get("not_passing") or []]
    if not not_passing:
        return []
    if not _record_tests(green, "passed") & set(not_passing):
        # Green's own run did not pass them either (it ran other tests), so
        # nothing "helped" them - they simply do not pass yet.
        return [
            f"the frozen Red tests behind {label} do not pass: {not_passing[:5]} - neither "
            "Green's own run nor the run of those tests alone passed them. Make the product "
            "pass the tests Red recorded, and record Green over them"
        ]
    return [
        f"the frozen Red tests behind {label} do not pass on their own: {not_passing[:5]}. "
        "They passed in the full run only because something else in it made them pass - a "
        "test that patches the product or leaves state behind, or an option on the command "
        "line. Make the product pass them by itself"
    ]


def green_coverage_errors(red_file: Path, green_file: Path, label: str) -> list[str]:
    """Green must have passed the tests Red saw fail - checked here, not only when recorded.

    `green_covers_red` ran when the Green evidence was written, and the record
    is written even when that check fails, so a Green over a different test
    closed this gate. The isolated run covers Reds frozen per test; a JVM Red
    (frozen per file, no isolated run) had nothing else.
    """
    red = _load_record(red_file)
    green = _load_mapping(green_file)
    if green is None or red.get("result") != "expected-failure":
        return []
    failed = _record_test_list(red, "failed")
    if not failed:
        return []
    if no_test_ran(*_run_of(green)):
        return []  # the evidence check names it, and why: this run ran no test
    if not isinstance(green.get("tests"), dict):
        return [
            f"{label} has no runner report, so it does not show the tests Red recorded as failing "
            f"now passing ({failed[:5]}); record Green with the runner Red used"
        ]
    passed = _record_tests(green, "passed")
    missing = [t for t in failed if t not in passed]
    if not missing:
        return []
    return [
        f"{label} did not pass the tests Red recorded as failing: {missing[:5]}. Run the "
        "Red tests in Green and make the product pass them"
    ]


def change_test_ids(change_path: Path) -> set[str]:
    """The tests a Change's own records name: what its verification must pass.

    Red's failing tests of every task not cancelled, the already-passing tests of a
    superseded task (its test stays as regression), and every regression run's passing
    tests.
    """
    ids: set[str] = set()
    for task_file, meta in _frontmatters(change_path / "tasks"):
        if meta.get("status") == "cancelled":
            continue
        tid = str(meta.get("id") or task_file.stem)
        red = _load_record(change_path / "evidence" / "red" / f"{tid}.yaml")
        ids |= _record_tests(red, "failed")
        if meta.get("status") == "superseded":
            ids |= _record_tests(red, "passed")
        ids |= _record_tests(_load_record(change_path / "evidence" / "regression" / f"{tid}.yaml"), "passed")
    return ids


def verification_coverage_errors(change_path: Path) -> list[str]:
    """Verification must run and pass every test the Change's records name.

    Gemma 31B shakedown cls-g31p2-m02 (2026-10-04): with `tests/test_stats.py` still
    failing, the Worker left that file out of the verification command, the run exited 0,
    and the converged gate closed. The gate checked only that a run existed and passed.
    """
    expected = change_test_ids(change_path)
    if not expected:
        return []
    run = _load_record(change_path / "evidence" / "verification" / "run.yaml")
    if not run:
        return []  # a missing or unreadable run is reported on its own
    if run.get("exit_code") == 0 and no_test_ran(*_run_of(run)):
        return []  # the evidence check names it, and why: this run ran no test
    if not isinstance(run.get("tests"), dict):
        return [
            "Gate converged: the verification run has no runner report, so it does not show "
            f"which tests it ran; the Change's records name {len(expected)} (for example "
            f"{sorted(expected)[:3]}). Record verification with the runner the tasks used"
        ]
    passed = _record_tests(run, "passed")
    missing = sorted(expected - passed)
    if not missing:
        return []
    return [
        f"Gate converged: the verification run did not pass {len(missing)} of the "
        f"{len(expected)} tests this Change's Red and regression records name: {missing[:5]}. "
        "Verification runs the whole suite; make those tests pass and record verification again"
    ]


def _run_of(record: dict[str, Any]) -> tuple[object, object, str]:
    """A record's run as `no_test_ran` reads it: command, runner report, summary."""
    return record.get("command"), record.get("tests"), str(record.get("summary") or "")


def _ran_no_test(record: dict[str, Any], label: str) -> list[str]:
    """`no_test_error` for a passing record."""
    return no_test_error(label, *_run_of(record)) if record.get("exit_code") == 0 else []


def task_evidence_summary(change_path: Path, repo_root: Path) -> dict[str, dict[str, Any]]:
    """Per task, what its Red, Green and regression records say, as the Core judges them.

    Reference run ref-m03-347 (2026-10-07): told by the verify skill that the Core had already
    checked the evidence, the reference still opened every Red/Green/regression record to see for
    itself - 25 files in one call. The Core writes what it knows into coverage.yaml instead, with
    the same checks the implemented gate makes, so Verify reads one file.
    """
    current = manifest_module.base_revision(repo_root)
    evidence = change_path / "evidence"
    code_route = load_change_route(change_path)[0] == "code"
    summary: dict[str, dict[str, Any]] = {}
    for tid, meta in sorted(_task_frontmatter_by_id(change_path).items()):
        row: dict[str, Any] = {"status": str(meta.get("status") or "unknown")}
        problems: list[str] = []
        red_file = evidence / "red" / f"{tid}.yaml"
        green_file = evidence / "green" / f"{tid}.yaml"
        reg_file = evidence / "regression" / f"{tid}.yaml"
        red = _load_record(red_file)
        row["red"] = (
            f"{red.get('result')} ({red.get('failure_category') or '-'}), "
            f"{len(_record_tests(red, 'failed'))} failing test(s)"
            if red else "none"
        )
        if row["status"] in _TASKS_CLOSED:
            row["green"] = row["regression"] = f"not owed ({row['status']})"
        else:
            green = _load_record(green_file)
            row["green"] = str(green.get("result")) if green else "none"
            if green:
                label = f"green of {tid}"
                problems += _ran_no_test(green, label)
                problems += green_record_errors(
                    red_file, green_file, repo_root, route="code" if code_route else "", label=label
                )
                if green.get("base_revision") and green.get("base_revision") != current:
                    problems.append(f"{label} predates later changes to docs/spec/** or src/**")
            reg = _load_record(reg_file)
            row["regression"] = "none"
            if reg:
                fresh = reg.get("base_revision") == current
                row["regression"] = f"{reg.get('result')}, {'current tree' if fresh else 'STALE'}"
                problems += _ran_no_test(reg, f"regression of {tid}")
                if not fresh:
                    problems.append(f"regression of {tid} predates later changes to docs/spec/** or src/**")
        row["problems"] = problems
        summary[tid] = row
    return summary


def green_record_errors(
    red_file: Path, green_file: Path, repo_root: Path, *, route: str, label: str
) -> list[str]:
    """What the implemented gate holds against one Green record, in the gate's order.

    One list for the three places that judge a Green - the `implemented` gate, the coverage
    summary Verify reads, and `deltafuse evidence` when it records the Green - which had
    each kept their own, different selection (codebase audit 2026-10-21): a Green over an
    already-green Red or with no Red at all was recorded "authentic" and refused a step later.
    """
    if not red_file.is_file():
        return [f"{label} has no matching Red evidence"]
    if route != "code":
        return []
    return (
        _already_green_red_errors(red_file, label)
        + frozen_oracle_errors(red_file, repo_root, label)
        + green_coverage_errors(red_file, green_file, label)
        + isolation_errors(red_file, green_file, label)
    )


def _already_green_red_errors(red_file: Path, label: str) -> list[str]:
    """An already-green Red proves no delta, so it cannot carry `implemented`.

    Green is checked against the Red record's own `tests.failed`
    (green_covers_red), which is empty when the oracle already passed on
    unchanged product code: the implemented gate closed on a product nobody had
    modified, and nothing downstream could tell. Declare may still record the
    observation - it is a legal Declare outcome, and a stopping one.
    """
    if _load_record(red_file).get("result") != "already-green":
        return []
    return [
        f"{label} answers an already-green Red - the "
        "declared oracle passed on unchanged product code, so there is no failure for this "
        "Green to have removed and nothing here proves a delta. Declare a Red that fails for "
        "the expected public reason, or, if the requirement is genuinely already met, close "
        "the Change on the no-op path (terminal status 'not-reproduced') instead of Implement"
    ]


# Evidence phase -> (the phase whose write contract its changed_paths must keep, its gate).
CONTRACT_GATES = {
    "red": ("declare", "declaring"),
    "green": ("implement", "implemented"),
    "regression": ("implement", "implemented"),
}


def _validate_evidence_changed_paths_contract(
    change_path: Path,
    evidence_phase: str,
    contract_phase: str | None = None,
    *,
    gate: str | None = None,
    route: str = "code",
    only_file: str | None = None,
) -> list[str]:
    """RM-002: evidence changed_paths must stay inside route write globs.

    `contract_phase` and `gate` default to the evidence phase's own (CONTRACT_GATES).
    `only_file` limits the check to one record (`deltafuse evidence` asks about the one it
    just wrote).

    Declare additionally honours the task's own `allowed_paths`: on a compiled
    language the test cannot reference a symbol that does not exist yet, so the
    throwing stub has to be written in Declare - which is what
    declare/SKILL.md tells the Worker to do and why test_reports.py reads a JVM
    `<error>` as a test that ran and failed. The task cannot use this to widen
    its envelope in Declare: `allowed_paths` is already bounded by its slice at
    the `decomposed` gate (task_envelope_errors) and `tasks/**` is outside
    Declare's write scope.
    """
    errors: list[str] = []
    ev_dir = change_path / "evidence" / evidence_phase
    if not ev_dir.is_dir():
        return errors
    contract_phase = contract_phase or CONTRACT_GATES[evidence_phase][0]
    gate = gate or CONTRACT_GATES[evidence_phase][1]
    write_globs = phase_write_globs(contract_phase, route, product_root_of(change_path))
    tasks = _task_frontmatter_by_id(change_path)
    sibling_declared = [
        p
        for meta in tasks.values()
        if meta.get("status") != "cancelled" and isinstance(meta.get("allowed_paths"), list)
        for p in meta["allowed_paths"]
        if isinstance(p, str)
    ]
    for ev_file in ev_dir.glob("*.yaml"):
        if only_file is not None and ev_file.name != only_file:
            continue
        try:
            ev_data = yaml.safe_load(ev_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(ev_data, dict):
            continue
        changed = ev_data.get("changed_paths") or []
        if not isinstance(changed, list):
            continue
        rel_paths = [p for p in changed if isinstance(p, str)]
        task_id = ev_data.get("task")
        declared: list[str] = []
        forbidden: list[str] = []
        if isinstance(task_id, str) and task_id in tasks:
            raw_allowed = tasks[task_id].get("allowed_paths") or []
            if isinstance(raw_allowed, list):
                declared = [p for p in raw_allowed if isinstance(p, str)]
            raw = tasks[task_id].get("forbidden_paths") or []
            if isinstance(raw, list):
                forbidden = [p for p in raw if isinstance(p, str)]
        allowed_globs = list(write_globs)
        if evidence_phase == "red" and route == "code":
            allowed_globs += declared
            # A sibling's stub, written in its own Declare, is in every later Red's
            # Core-computed changed_paths: nothing commits between tasks. ref-m02-340
            # (2026-10-05): TASK-002's stub src/ratelimit/policy.py failed the gate for
            # TASK-001 and TASK-003, and no retaken Red could drop it.
            allowed_globs += sibling_declared
        layout = product_layout(product_root_of(change_path))
        for rel in rel_paths:
            for msg in validate_paths_against_globs(
                [rel],
                allowed_globs,
                label=f"Gate {gate} {evidence_phase} changed_paths of {ev_file.name}",
            ):
                if route == "code" and not layout.is_guarded(rel):
                    # Since R5 a dirty `README.md`, a build file or un-ignored build output is
                    # in the Core-computed set: say what it is, not what Red may write.
                    errors.append(msg + _OUTSIDE_CODE_ROOTS_HINT.format(roots=", ".join(layout.code_roots)))
                else:
                    errors.append(msg + (_RED_WRITES_HINT if evidence_phase == "red" else ""))
        if route in {"docs", "ops"}:
            for rel in rel_paths:
                if is_product_code_path(rel, product_root_of(change_path)):
                    errors.append(
                        f"Gate {gate}: {ev_file.relative_to(change_path)} {route} route "
                        f"must not write {' or '.join(code_write_globs(product_root_of(change_path)))} "
                        f"('{rel}')"
                    )
        for rel in rel_paths:
            if path_is_listed(rel, forbidden):
                errors.append(
                    f"Gate {gate}: {ev_file.relative_to(change_path)} changed_paths "
                    f"'{rel}' is listed in task forbidden_paths"
                )
    return errors


def _spec_delta_ops(spec_delta_file: Path) -> tuple[dict[str, list[str]], list[str]]:
    ops: dict[str, list[str]] = {"added": [], "modified": [], "removed": []}
    errors: list[str] = []
    if not spec_delta_file.is_file():
        return ops, errors
    try:
        meta, _ = parse_frontmatter(spec_delta_file.read_text(encoding="utf-8"))
    except Exception as ex:
        return ops, [f"spec-delta.md frontmatter error: {ex}"]
    if not isinstance(meta, dict):
        return ops, errors
    for key in ops:
        raw = meta.get(key) or []
        if not isinstance(raw, list):
            errors.append(f"spec-delta.md: {key} must be a list")
            continue
        for item in raw:
            if isinstance(item, str):
                ops[key].append(item)
            else:
                errors.append(f"spec-delta.md: {key} entries must be strings")
    return ops, errors


def _validate_spec_delta_matches_disk(
    repo_root: Path,
    ops: dict[str, list[str]],
    *,
    gate: str,
) -> list[str]:
    """RM-008: added/modified must exist; removed must be gone. Not a spec merge on archive."""
    errors: list[str] = []
    for kind in ("added", "modified"):
        for sref in ops.get(kind) or []:
            if not spec_ref_is_under_docs_spec(sref, repo_root):
                errors.append(
                    f"Gate {gate}: spec-delta {kind} '{sref}' must resolve under docs/spec/"
                )
                continue
            s_err = validate_spec_ref(sref, repo_root)
            if s_err:
                errors.append(f"Gate {gate}: spec-delta {kind} is not on disk: {s_err}")
    for sref in ops.get("removed") or []:
        if not spec_ref_is_under_docs_spec(sref, repo_root):
            errors.append(
                f"Gate {gate}: spec-delta removed '{sref}' must resolve under docs/spec/"
            )
            continue
        s_err = validate_spec_ref(sref, repo_root)
        if s_err is None:
            errors.append(
                f"Gate {gate}: spec-delta removed '{sref}' is still present in docs/spec/"
            )
        elif "Path traversal" in s_err:
            errors.append(f"Gate {gate}: {s_err}")
    return errors


_OUTSIDE_CODE_ROOTS_HINT = (
    " (it lies outside the product's code roots ({roots}): if it is not this task's work, commit "
    "or revert it; a Change writes it only when the human names it in `workflow.code_roots`; "
    "build output and caches belong in .gitignore)"
)
_RED_WRITES_HINT = (
    " (Red writes tests, plus only the product paths this task's allowed_paths declares - a "
    "compiled-language stub; the rest of the product code is written in Implement, after Red "
    "is recorded)"
)


def _red_category_hint(ev_data: dict) -> str:
    """Why a Red record is not a behavioural failure, and what is not the fix.

    Gemma read only the category and edited product code to make a test fail on
    an assertion (gemma-334-probe M01), when the record's own summary said its
    command had never run.
    """
    if ev_data.get("failure_category") == "test-own-error":
        # ref-m02-339: `set & tuple` in the test body itself (core/red_cause.py).
        return (
            ". A test failed on an error in its own code that no product code can change, "
            "so it would never pass; `deltafuse evidence` named the test and the line. Fix "
            "the test so it fails only because the behaviour is missing, and record Red again"
        )
    if ev_data.get("failure_category") == "not-the-tasks-tests":
        # Audit 2026-11-16 (df-evidence #1).
        return (
            ". The run failed, but not on this task's own tests (the test files it declared, or "
            "those its command names): they passed or did not run. A failure of another test is "
            "not this task's Red - write or name the test that shows the missing behaviour"
        )
    if ev_data.get("failure_category") == "environment-error":
        # Audit 2026-11-16 (df-evidence #7).
        return (
            ". A test failed on its environment - a test data file that does not exist, or a "
            "package that is not installed - which no product change turns green; "
            "`deltafuse evidence` named the test and the cause. Fix the test's environment, "
            "and record Red again"
        )
    if ev_data.get("failure_category") == "tests-not-named":
        return (
            ". The record does not say which tests are this task's: declare the test file "
            "(it is in changed_paths once written) or name it on the command line, and record "
            "Red again"
        )
    summary = str(ev_data.get("summary") or "").strip().splitlines()
    last = summary[-1].strip()[:160] if summary else ""
    said = f"; the record says: {last}" if last else ""
    return (
        f"{said}. The test did not run to a failure: fix the test or the command and "
        "record Red again. Do not edit product code in this phase - a test that calls an "
        "API which does not exist yet fails with AttributeError or TypeError, and that "
        "is a legitimate Red"
    )


def _uncharacterized_draft_errors(change_path: Path, repo_root: Path) -> list[str]:
    """q6 5(b), D7: once the baseline is accepted, a Change does not start on inherited code
    nobody has characterized.

    A draft whose `code_roots` hold code is that case. A draft whose roots hold nothing is
    the new capability q8 lets a Worker propose in Analyze - it must not be stopped, and
    neither must any draft while the baseline is still `draft` (the Bootstrap profile).
    The test is the code on disk, not only a non-empty list: a proposal may name the
    directory it means to create.
    """
    from deltafuse.core.capability import draft_capabilities
    from deltafuse.core.leash import load_baseline
    from deltafuse.core.ownership import (
        DIRECT_SUFFIX,
        capability_code_roots,
        is_direct_root,
        routed_capabilities,
    )

    if load_baseline(repo_root) != "accepted":
        return []
    routed = sorted(routed_capabilities(change_path))
    drafts = draft_capabilities(repo_root, routed)
    if not drafts:
        return []
    roots = capability_code_roots(repo_root)
    out: list[str] = []
    for name in drafts:
        prefixes = roots.get(name) or next(
            (v for k, v in roots.items() if k.endswith("." + name)), []
        )
        for prefix in prefixes:
            direct = is_direct_root(prefix)
            base = repo_root / (prefix[: -len(DIRECT_SUFFIX)] if direct else prefix.rstrip("/"))
            # A direct root `dir/*` holds only the files lying in `dir`; a tree root, all below.
            candidates = base.iterdir() if direct and base.is_dir() else base.rglob("*")
            if base.is_dir() and any(
                p.is_file() and "__pycache__" not in p.parts for p in candidates
            ):
                out.append(
                    f"Gate analyzed: capability '{name}' is a draft and its code_roots hold code "
                    f"({prefix}) that no characterization pins; characterize it first and set it "
                    "active before routing a Change into it"
                )
                break
    return out


def _draft_capability_errors(gate: str, change_path: Path, repo_root: Path) -> list[str]:
    """A capability this Change routes into must be the human's before it closes.

    The Worker may propose one in Analyze (`deltafuse capability propose`,
    q8 decision) and the catalog carries it as a draft until the human accepts
    the spec at the `specified` gate. Checked again at `converged`: this is the
    catalog rule q6 was holding - no Change converges into a draft.
    """
    from deltafuse.core.analyze import routing_primary_capabilities
    from deltafuse.core.capability import draft_capabilities

    drafts = draft_capabilities(repo_root, routing_primary_capabilities(change_path))
    return [
        f"Gate {gate}: capability '{name}' is still a draft in "
        "docs/spec/_capabilities.yaml; the human accepts it (status: active) "
        "together with the specification"
        for name in drafts
    ]


def missing_analyze_artifacts(change_path: Path | str) -> list[str]:
    """Analyze substeps not yet on disk. `analyzed` requires this list to be empty.

    A Change cannot close Analyze without routing.yaml, slices/, and coverage.yaml.
    One slice file does not cover two routing primary capabilities; that is a
    separate `analyzed` error from `uncovered_primary_capabilities`.
    """
    path = Path(change_path)
    missing: list[str] = []
    if not (path / "routing.yaml").is_file():
        missing.append("routing.yaml")
    slices = path / "slices"
    if not slices.is_dir() or not any(slices.glob("*.md")):
        missing.append("slices/")
    if not (path / "coverage.yaml").is_file():
        missing.append("coverage.yaml")
    return missing


def _spec_delta_status(spec_delta_file: Path) -> str | None:
    raw = (_frontmatter(spec_delta_file) or {}).get("status")
    return raw if isinstance(raw, str) else None


def _decision_errors(gate: str, change_id: str, repo_root: Path) -> list[str]:
    """Every gate stands on answered Decisions (FL-5); the journal itself is checked with the chain.

    These checks ran at `analyzed` and `specified` only, so a Decision bound to the Change that
    appeared later - `proposed`, or written `accepted` by hand during Verify - stopped neither
    `converged` nor `archive`.
    """
    errors: list[str] = []
    unresolved = find_unresolved_decisions_for_change(change_id, repo_root)
    if unresolved:
        errors.append(
            f"Gate {gate}: Change '{change_id}' is blocked-on-decision: {'; '.join(unresolved)}"
        )
    unrecorded = find_unrecorded_terminal_decisions_for_change(change_id, repo_root)
    if unrecorded:
        errors.append(f"Gate {gate}: {'; '.join(unrecorded)}")
    return errors


def _human_gate_errors(
    *,
    gate: str,
    change_id: str,
    change_status: str | None,
    repo_root: Path,
    spec_delta_file: Path,
    require_spec_acceptance: bool = False,
) -> list[str]:
    errors: list[str] = []
    if gate != "specified":
        return errors
    spec_status = _spec_delta_status(spec_delta_file)
    if spec_status in TERMINAL_STATUSES:
        rel = spec_delta_file.resolve().relative_to(repo_root.resolve()).as_posix()
        from deltafuse.core.transitions import verdict_stands

        if not verdict_stands(
            spec_delta_file.parent,
            rel=rel,
            verdict="spec",
            status=spec_status,
            artifact_id=change_id,
            artifact=spec_delta_file,
        ):
            errors.append(
                f"Gate specified: spec-delta.md is {spec_status} without deltafuse decide"
            )
    # Worker-facing (A-11, B-7): these say the human decides and point to `next`; they never
    # print the decide command, which a Worker could run itself when no password is set.
    if change_status == "specified" and spec_status != "accepted":
        errors.append(
            "Gate specified: specified requires the human's accepted verdict on spec-delta.md "
            f"(got {spec_status!r}); it waits for the human (Human Gate) - run `deltafuse next`"
        )
    # The proposed path to 'specified' is the Human Gate itself: leaving
    # specification-proposed needs the human's accepted verdict. Without this a
    # spec delta still 'proposed' passed the gate, and the Worker could run
    # `deltafuse advance --gate specified` past the human (q0, campaign
    # 20260921T072327Z). The terminal-status check above then proves the
    # verdict came through decide.
    if (
        require_spec_acceptance
        and change_status == "specification-proposed"
        and spec_status != "accepted"
    ):
        errors.append(
            "Gate specified: leaving specification-proposed needs the human's accepted verdict on "
            f"spec-delta.md (got {spec_status!r}); it waits for the human (Human Gate), whose verdict "
            "applies this gate - the Worker does not run it: run `deltafuse next`"
        )
    return errors


def coverage_claim_errors(
    change_path: Path, route: str, *, document: dict[str, Any] | None = None
) -> list[str]:
    """Each claim has live tasks of its own slice, and its evidence links are files on disk that
    belong to those tasks: green, and regression on the code route.

    Audit 2026-11-16 (df-gates #3, df-evidence #12): the gate asked only that the `green` and
    `regression` links were non-empty strings, so a hand edit of coverage.yaml naming another
    task's records covered a claim that had no task, and the Change converged. The document is
    the one the Core derives now; a hand-written file is read only when it cannot be derived,
    and is checked against the disk the same way.
    """
    change_path = Path(change_path)
    if document is None:
        document = _derived_coverage(change_path)
    if document is None:
        cov_file = change_path / "coverage.yaml"
        if not cov_file.is_file():
            return []
        try:
            document = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - the package validation reports an unreadable file
            return []
    claims = document.get("claims") if isinstance(document, dict) else None
    if not isinstance(claims, dict):
        return []
    tasks = _task_frontmatter_by_id(change_path)
    errors: list[str] = []
    for cid, claim in claims.items():
        if not isinstance(claim, dict):
            continue
        listed = [t for t in claim.get("tasks") or [] if isinstance(t, str)]
        own = [
            t for t in listed
            if t in tasks and tasks[t].get("status") != "cancelled" and tasks[t].get("slice") == claim.get("slice")
        ]
        if not own:
            errors.append(
                f"Gate converged: claim '{cid}' has no task in its slice {claim.get('slice')!r}, so nothing "
                "implements or tests it; Decompose gives that slice a task (a `tasks-missing` gap)"
            )
        evidence = claim.get("evidence") if isinstance(claim.get("evidence"), dict) else {}
        required: tuple[str, ...] = ("green", "regression") if route == "code" else ("green",)
        if own and all(tasks[t].get("status") == "superseded" for t in own):
            # Audit 2026-11-17 (FE-7): every task of the claim found its requirement already met
            # (an `already-green` Red) and was superseded. A superseded task has no Green - the
            # Core refuses one - so asking this claim for a green and a regression mapping left
            # the Change with no way to converge. Its proof is that Red: the tests in it passed
            # on the unchanged product, and the verification run must pass them again
            # (`change_test_ids`).
            required = ()
            unproven = [
                t for t in own
                if _load_record(change_path / "evidence" / "red" / f"{t}.yaml").get("result") != "already-green"
            ]
            if unproven:
                errors.append(
                    f"Gate converged: claim '{cid}' rests on superseded task(s) {', '.join(unproven)} with no "
                    "`already-green` Red record: a task is superseded when its Red shows the requirement is "
                    "already met, and that record is the claim's proof. Record the task's Red "
                    "(`deltafuse evidence <change-dir> --phase red --task <id> -- <command>`), or reopen the task"
                )
        missing = [phase for phase in required if not evidence.get(phase)]
        if missing:
            errors.append(
                f"Gate converged: claim '{cid}' in coverage.yaml is missing {' and '.join(missing)} evidence mapping"
            )
        for phase in ("red", "green", "regression"):
            link = evidence.get(phase)
            if not isinstance(link, str) or not link:
                continue
            rel = link.replace("\\", "/")
            stem = Path(rel).stem
            if rel != f"evidence/{phase}/{stem}.yaml" or stem not in own or not (change_path / rel).is_file():
                errors.append(
                    f"Gate converged: claim '{cid}' links {phase} evidence '{link}', which is not a record "
                    f"of its own tasks ({', '.join(own) or 'none'}); coverage.yaml is the Core's - do not "
                    "edit it by hand"
                )
    return errors


def _derived_coverage(change_path: Path) -> dict[str, Any] | None:
    """coverage.yaml as the Core would write it now, or None when it cannot."""
    from deltafuse.core.analyze import CoverageError, build_coverage_document

    try:
        return build_coverage_document(change_path)
    except (CoverageError, OSError):
        return None


def check_gate(
    change_dir: Path | str,
    gate: str,
    registry: SchemaRegistry | None = None,
    *,
    assume_status: str | None = None,
    human: bool = True,
) -> list[str]:
    """Gate errors for a Change, with the cause first when a file was written by hand."""
    from deltafuse.core.transitions import GATE_TARGETS

    if str(gate).lower() not in GATE_TARGETS:
        # Codebase audit 2026-10-21: an unknown gate fell through every branch and "passed",
        # while `advance` refuses the same name.
        return [f"unknown gate '{gate}'; expected one of {sorted(GATE_TARGETS)}"]
    from deltafuse.core.config import human_settings_as_committed

    # B-6: the gate judges evidence by the human's settings as committed, not as the Worker left them.
    with human_settings_as_committed(find_repo_root(Path(change_dir))):
        errors = _check_gate(change_dir, gate, registry, assume_status=assume_status, human=human)
    if not errors:
        return errors
    return _hand_written_causes(Path(change_dir), errors) + errors


def _hand_written_causes(change_path: Path, errors: list[str]) -> list[str]:
    """Name the cause once when a hand-written file is what the schema errors are about.

    glm-4.7-flash wrote routing, slices and `change.yaml` by hand: the leash refused them, but
    the files stayed, and every later gate answered with their schema errors (39 x 3
    `[deltas -> N] is a required property`, 34 for routing.yaml). A Worker patching those
    one at a time never learned the file should not exist in that form.
    """
    from deltafuse.core.leash import hand_written_errors, structural_kind
    from deltafuse.core.receipts import vouched as vouched_digests

    try:
        root = find_repo_root(change_path)
        vouched = vouched_digests(root)
        rel_dir = change_path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return []
    notes: list[str] = []
    candidates = [change_path / "routing.yaml", change_path / "spec-delta.md"]
    for folder in ("slices", "tasks"):
        if (change_path / folder).is_dir():
            candidates += sorted((change_path / folder).glob("*.md"))
    for path in candidates:
        if not path.is_file() or not any(path.name in err for err in errors):
            continue
        rel = f"{rel_dir}/{path.relative_to(change_path).as_posix()}"
        kind = structural_kind(rel)
        if kind and hand_written_errors(root, rel, head=None, vouched=vouched):
            notes.append(
                f"{path.name} was written by hand, not through the Artifact Writer, so the errors "
                f"about it below are the file's, not yours to patch one by one: delete it and "
                f"recreate it with `deltafuse artifact write --kind {kind} --change {rel_dir}`"
            )
    if sum(1 for err in errors if err.startswith("change.yaml:")) >= 3:
        notes.append(
            "change.yaml has several schema errors: its fields are written with "
            f"`deltafuse artifact write --kind change --change {rel_dir}`, not edited by hand"
        )
    return notes


def _check_gate(
    change_dir: Path | str,
    gate: str,
    registry: SchemaRegistry | None = None,
    *,
    assume_status: str | None = None,
    human: bool = True,
) -> list[str]:
    """Gate errors for a Change. ``assume_status`` evaluates the gate as if
    change.yaml held that status, without writing it: the Core asks "would
    this pass once moved?" before it moves anything. ``human=False`` leaves out
    everything only the human can supply - the verdict a Human Gate waits for and
    a capability catalog still in ``draft`` - and is only for checking whether a
    spec delta is ready to be put in front of the human at all."""
    change_path = Path(change_dir).resolve()
    errors, loaded_route = _validate_package(change_path, registry)

    repo_root = find_repo_root(change_path)
    errors.extend(product_pin_errors(repo_root))

    # V3-FIX-009: a gate may only be evaluated on top of an intact Core
    # receipt chain; hand-edited statuses halt before gate logic.
    from deltafuse.core.transitions import receipt_chain_errors

    errors.extend(receipt_chain_errors(repo_root, change_path))
    req_file = change_path / "request.md"
    spec_delta_file = change_path / "spec-delta.md"
    tasks_dir = change_path / "tasks"

    change_id: str = change_path.name
    change_status: str | None = None
    intent: str | None = None
    change_file = change_path / "change.yaml"
    if change_file.is_file():
        try:
            cdata = yaml.safe_load(change_file.read_text(encoding="utf-8"))
            if isinstance(cdata, dict):
                if "id" in cdata:
                    change_id = cdata["id"]
                change_status = cdata.get("status")
                intent = cdata.get("intent") if isinstance(cdata.get("intent"), str) else None
        except Exception:
            pass
    if assume_status is not None:
        change_status = assume_status

    gate_lower = gate.lower()
    # Intent as Intake left it, from the Core's receipt (FL-1); change.yaml only when no
    # transition recorded it.
    from deltafuse.core.transitions import intake_facts

    facts = intake_facts(change_path)
    errors.extend(_intake_intent_errors(gate_lower, intent, facts))
    if isinstance(facts.get("intent"), str):
        intent = facts["intent"]
    if loaded_route is None:
        # The package was refused before its route was read; the gates that use it read it.
        loaded_route = load_change_route(change_path)
        if gate_lower in {"declaring", "implemented", "converged"}:
            errors.extend(loaded_route[1])
    route = loaded_route[0]

    errors.extend(_decision_errors(gate_lower, change_id, repo_root))
    if gate_lower in {"decomposed", "declaring", "implemented", "converged"}:
        errors.extend(f"Gate {gate_lower}: {e}" for e in closed_task_errors(change_path, repo_root, change_id))

    if gate_lower == "intake":
        if not req_file.is_file():
            errors.append("Gate intake: request.md is missing")
        elif not extract_claims_from_request(req_file.read_text(encoding="utf-8", errors="replace")):
            # The scaffold `deltafuse new` writes has no claims: Intake closes on the normalized request,
            # not on the stub (a Worker that advanced while its write failed stamped the stub).
            errors.append("Gate intake: request.md has no claims (CR-001, ...); write the normalized request first")
        if intent == "bugfix" and not facts:
            errors.extend(_bugfix_intake_spec_errors(repo_root))

    elif gate_lower == "analyzed":
        if not req_file.is_file():
            errors.append("Gate analyzed: request.md is missing")
        for artifact in missing_analyze_artifacts(change_path):
            if artifact == "routing.yaml":
                errors.append("Gate analyzed: routing.yaml is missing")
            elif artifact == "slices/":
                errors.append("Gate analyzed: at least one slice file in slices/ is required")
            elif artifact == "coverage.yaml" and _derived_coverage(change_path) is None:
                # The Core derives coverage and `advance` writes it; the gate
                # asks only whether it can be derived (roadmap item 4, box A).
                errors.append("Gate analyzed: coverage.yaml is missing")
        for cap in uncovered_primary_capabilities(change_path):
            errors.append(
                f"Gate analyzed: routing capability '{cap}' has no slice"
            )
        errors.extend(unrouted_name_family_errors(change_path, repo_root))
        errors.extend(_uncharacterized_draft_errors(change_path, repo_root))

    elif gate_lower == "specified":
        if not spec_delta_file.is_file():
            errors.append("Gate specified: spec-delta.md is missing")
        if human:
            # A capability still in `draft` is the human's to accept, and they
            # accept it together with the specification - so it cannot be a
            # precondition of handing that specification to them. Demanding it
            # here deadlocked specify: `specification-proposed` refused until the
            # catalog was active, and `decide --spec` refused until the Change was
            # proposed. Checked again at `converged`, which no proposal skips.
            errors.extend(_draft_capability_errors("specified", change_path, repo_root))
        errors.extend(
            _human_gate_errors(
                gate="specified",
                change_id=change_id,
                change_status=change_status,
                repo_root=repo_root,
                spec_delta_file=spec_delta_file,
                require_spec_acceptance=human,
            )
        )
        errors.extend(
            _validate_specified_live_spec(
                change_path,
                repo_root,
                change_status,
                spec_delta_file,
                registry or SchemaRegistry(),
            )
        )

    elif gate_lower == "decomposed":
        if not tasks_dir.is_dir() or not list(tasks_dir.glob("*.md")):
            errors.append("Gate decomposed: at least one task file in tasks/ is required")
        errors.extend(_specification_errors("decomposed", intent, change_id, repo_root, change_path, spec_delta_file))

        # DF3-006 / SEC-04: a task cannot widen its write envelope by
        # editing YAML; allowed_paths must stay inside slice target_paths.
        from deltafuse.core.leash import task_envelope_errors, unreachable_green_errors

        errors.extend(task_envelope_errors(change_path))
        errors.extend(f"Gate decomposed: {e}" for e in unreachable_green_errors(change_path))

    elif gate_lower == "declaring":
        red_dir = change_path / "evidence" / "red"
        if not red_dir.is_dir() or not list(red_dir.glob("*.yaml")):
            errors.append("Gate declaring: Red evidence in evidence/red/ is required")
        errors.extend(_tasks_behind_gate(change_path, "declaring", RED_TAKEN_STATUSES, ("red",)))
        errors.extend(_specification_errors("declaring", intent, change_id, repo_root, change_path, spec_delta_file))
        errors.extend(_validate_evidence_changed_paths_contract(change_path, "red", route=route))

    elif gate_lower == "implemented":
        green_dir = change_path / "evidence" / "green"
        reg_dir = change_path / "evidence" / "regression"
        if not green_dir.is_dir() or not list(green_dir.glob("*.yaml")):
            errors.append("Gate implemented: Green evidence in evidence/green/ is required")
        if route == "code":
            if not reg_dir.is_dir() or not list(reg_dir.glob("*.yaml")):
                errors.append("Gate implemented: Regression evidence in evidence/regression/ is required")
        behind = _tasks_behind_gate(
            change_path,
            "implemented",
            _TASKS_IMPLEMENTED,
            ("green", "regression") if route == "code" else ("green",),
        )
        if any("every task must be implemented first" in e for e in behind):
            # Tasks still to implement come first, and an earlier task's stale
            # evidence is left out: the next task moves src again, and the queue
            # routes the re-run once every task is implemented. In q0 run
            # 20260921T181306Z the Worker re-ran TASK-001's evidence on the
            # first error instead of implementing TASK-002.
            errors[:] = behind + [e for e in errors if ": stale evidence:" not in e]
        else:
            errors.extend(behind)
        errors.extend(_specification_errors("implemented", intent, change_id, repo_root, change_path, spec_delta_file))
        errors.extend(_validate_evidence_changed_paths_contract(change_path, "green", route=route))
        errors.extend(_validate_evidence_changed_paths_contract(change_path, "regression", route=route))

        # DF3-006: Red and Green are bound to one test oracle — a Green stamp
        # without the task's own Red evidence does not close the gate.
        # A superseded or cancelled task is not implemented, so a Green recorded for it
        # proves nothing the gate needs. ref-m03-346 (2026-10-07): the reference recorded a
        # Green for a task superseded on an already-green Red, and this gate refused it as
        # "answers an already-green Red" with every task done - no step could clear it.
        closed = {
            tid for tid, meta in _task_frontmatter_by_id(change_path).items()
            if meta.get("status") in _TASKS_CLOSED
        }
        for green_file in sorted(green_dir.glob("*.yaml")):
            if green_file.stem in closed:
                continue
            red_file = change_path / "evidence" / "red" / green_file.name
            errors.extend(
                f"Gate implemented: {e}"
                for e in green_record_errors(
                    red_file, green_file, repo_root, route=route, label=f"green evidence '{green_file.name}'"
                )
            )

    elif gate_lower == "converged":
        ver_file = change_path / "verification.md"
        ver_run = change_path / "evidence" / "verification" / "run.yaml"
        if not ver_file.is_file():
            errors.append("Gate converged: verification.md is missing")
        else:
            errors.extend(_verification_outcome_errors(ver_file))
        if not ver_run.is_file():
            errors.append("Gate converged: evidence/verification/run.yaml is missing")
        elif route == "code":
            errors.extend(verification_coverage_errors(change_path))
        errors.extend(_draft_capability_errors("converged", change_path, repo_root))

        # Check all tasks frontmatter status (P1 / T3 / RM-005)
        if tasks_dir.is_dir():
            terminal = _TASKS_IMPLEMENTED | _TASKS_CLOSED
            for task_file in tasks_dir.glob("*.md"):
                try:
                    meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
                    task_status = meta.get("status")
                    if task_status not in terminal:
                        errors.append(
                            f"Gate converged: task '{task_file.name}' has non-terminal status '{task_status}' "
                            "(must be 'implemented', 'verified', 'cancelled', or 'superseded')"
                        )
                except Exception as ex:
                    errors.append(f"Gate converged: failed to parse task '{task_file.name}': {ex}")

        # Coverage evidence mapping check (P4). DF3-002 / F-02: route-aware —
        # docs/ops routes keep their own green oracle and are not required to
        # carry product-source regression evidence.
        errors.extend(coverage_claim_errors(change_path, route))

        if spec_delta_file.is_file():
            ops, parse_errs = _spec_delta_ops(spec_delta_file)
            errors.extend(f"Gate converged: {e}" for e in parse_errs)
            errors.extend(
                _validate_spec_delta_matches_disk(repo_root, ops, gate="converged")
            )
        errors.extend(_specification_errors("converged", intent, change_id, repo_root, change_path, spec_delta_file))

    return errors


def _spec_delta_changes_spec(spec_delta_file: Path) -> bool:
    """True when spec-delta.md is on disk and adds, modifies or removes anything (or is unreadable)."""
    if not spec_delta_file.is_file():
        return False
    ops, parse_errs = _spec_delta_ops(spec_delta_file)
    return bool(parse_errs) or any(ops.get(key) for key in ("added", "modified", "removed"))


_PROPOSE = (
    "propose spec-delta.md with `deltafuse state <change-dir> --change --status "
    "specification-proposed` and wait for the human's `deltafuse decide <change-dir> --spec`"
)


def _intake_intent_errors(gate: str, intent: str | None, facts: dict[str, Any]) -> list[str]:
    """change.yaml `intent` against the one the intake receipt recorded (FL-1)."""
    recorded = facts.get("intent")
    if not facts or recorded == intent:
        return []
    return [
        f"Gate {gate}: change.yaml intent is '{intent}', but Intake closed with '{recorded}'; intent "
        "is fixed at Intake and was edited since - restore it. The gates go by the recorded one"
    ]


def _bugfix_intake_spec_errors(repo_root: Path) -> list[str]:
    """A bugfix is opened on the specification as committed (FL-1, re-probe 2026-11-17).

    The intake receipt records `docs/spec/**` as the tree a Change that skips Specify must leave
    untouched. Intake is a Worker step: a requirement written into the specification before
    `advance --gate intake` became part of that record, and the Change converged with no Human
    Gate. Where git can tell, an uncommitted specification change stops the intake of a bugfix.
    """
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all", "--", "docs/spec"],
            cwd=repo_root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []  # no git: nothing to compare with
    dirty = sorted({line[3:].strip().strip('"') for line in proc.stdout.splitlines() if line.strip()})
    if not dirty:
        return []
    more = f" and {len(dirty) - 5} more" if len(dirty) > 5 else ""
    return [
        f"Gate intake: docs/spec/** has uncommitted changes - {', '.join(dirty[:5])}{more} - and this "
        "Change is a bugfix, which changes no specification and skips its Human Gate. Revert them, "
        "or have the human commit them if they are not this Change's; a Change that changes the "
        "specification takes another intent (`deltafuse state <change-dir> --change --intent feature`)"
    ]


def _unaccepted_spec_tree_errors(
    gate: str, facts: dict[str, Any], repo_root: Path, change_path: Path, *, has_delta: bool = True
) -> list[str]:
    """A Change with no accepted specification may not have moved `docs/spec/**` (FL-1).

    "The specification is unchanged" was the Worker's own label - `intent: bugfix` and no
    spec-delta.md - so a feature relabelled through the Artifact Writer added its requirement to
    the live specification and converged with no Human Gate. The Core compares the tree with the
    one its intake receipt recorded.
    """
    from deltafuse.core.spec_acceptance import spec_tree_changes

    changed = spec_tree_changes(change_path, repo_root, facts.get("spec"))
    if changed is None:
        return [
            f"Gate {gate}: the Core has no record of docs/spec/** at this Change's Intake (its first "
            "transition was not applied by `deltafuse advance`), so it cannot show the specification "
            f"is unchanged; this Change goes through the specification Human Gate: {_PROPOSE}"
        ]
    if not changed:
        return []
    more = f" and {len(changed) - 5} more" if len(changed) > 5 else ""
    head = (
        f"Gate {gate}: docs/spec/** changed since this Change's Intake - {', '.join(changed[:5])}{more} - "
        "and no human accepted it. A Change skips Specify only with the specification untouched: "
    )
    if not has_delta and gate != "decomposed":
        # O4 (round 2): past `analyzed` a Change with no spec-delta.md cannot propose one, and
        # `decide --spec --status rejected` has nothing to answer ("spec-delta.md is missing").
        # Typically another Change's accepted specification moved the tree under this bugfix.
        return [
            head + "restore those files if this Change wrote them; if they are another Change's "
            "accepted specification, this Change was opened on a specification that has since "
            "moved: the human closes it (`deltafuse decide <change-dir> --close --status rejected "
            '--note "<why>"`) and it is opened again on the specification as it now reads'
        ]
    return [
        head + f"restore those files, or {_PROPOSE} (from a later status the human sends it back with "
        "`deltafuse decide <change-dir> --spec --status rejected`)"
    ]


def _accepted_text_errors(gate: str, repo_root: Path, delta_rel: str, change_path: Path) -> list[str]:
    """The text the human accepted is still the text on disk (owner decision R3, FL-13).

    The acceptance signed spec-delta.md - anchors - so a requirement rewritten after the verdict
    converged as accepted. The receipt now records a digest of every section the delta and the
    slices cited; an edit of one makes every later gate refuse until the text is put back or
    the human answers again.
    """
    from deltafuse.core.receipts import latest_decide, records
    from deltafuse.core.spec_acceptance import changed_sections

    receipt = latest_decide(records(change_path), delta_rel) or {}
    sections = (receipt.get("act") or {}).get("spec_sections")
    again = (
        "the human sends the Change back with `deltafuse decide <change-dir> --spec --status "
        "rejected`, the Worker proposes the specification as it now reads, and the human accepts it"
    )
    if not isinstance(sections, dict):
        return [
            f"Gate {gate}: the acceptance of spec-delta.md does not record the specification text it "
            f"was given for, so it cannot be shown unchanged; {again}"
        ]
    moved = changed_sections(repo_root, sections)
    if not moved:
        return []
    more = f" and {len(moved) - 5} more" if len(moved) > 5 else ""
    return [
        f"Gate {gate}: the specification text changed after the human accepted it - {', '.join(moved[:5])}"
        f"{more}. The verdict was on that text: restore it, or {again}"
    ]


def _specification_errors(
    gate: str,
    intent: str | None,
    change_id: str,
    repo_root: Path,
    change_path: Path,
    spec_delta_file: Path,
) -> list[str]:
    """Every gate from `decomposed` on needs the specification the human accepted, or - for a
    bugfix alone - a specification nobody touched (df-gates #1, FL-1).

    The human's verdict is spec-delta.md `accepted` with a `decide --spec` receipt that is the
    latest verdict on that file and still matches its bytes. Without it only a bugfix whose
    spec-delta.md changes nothing goes on, and only while the Core's own diff of `docs/spec/**`
    since Intake is empty.
    """
    from deltafuse.core.transitions import intake_facts, verdict_stands

    status = _spec_delta_status(spec_delta_file)
    if spec_delta_file.is_file() and status == "accepted":
        rel = spec_delta_file.resolve().relative_to(repo_root.resolve()).as_posix()
        if verdict_stands(
            change_path, rel=rel, verdict="spec", status="accepted", artifact_id=change_id, artifact=spec_delta_file
        ):
            return _accepted_text_errors(gate, repo_root, rel, change_path)
    skipping = gate == "decomposed"
    if intent == "bugfix" and not _spec_delta_changes_spec(spec_delta_file):
        return _unaccepted_spec_tree_errors(
            gate, intake_facts(change_path), repo_root, change_path, has_delta=spec_delta_file.is_file()
        )
    if skipping and intent != "bugfix":
        return [
            f"Gate decomposed: a Change with intent '{intent or 'unknown'}' reaches Decompose only "
            f"through the specification Human Gate: {_PROPOSE}; only a bugfix with the spec "
            "unchanged goes from analyzed to decomposed"
        ]
    if skipping:
        return [
            "Gate decomposed: spec-delta.md changes the specification, so this bugfix goes through "
            f"the specification Human Gate: {_PROPOSE}; a bugfix skips Specify only with the spec unchanged"
        ]
    if not spec_delta_file.is_file():
        return [
            f"Gate {gate}: spec-delta.md is missing; a Change with intent '{intent or 'unknown'}' "
            "goes on only through the specification Human Gate"
        ]
    return [
        f"Gate {gate}: spec-delta.md is not accepted by the human (status {status!r}, or edited "
        "since `deltafuse decide <change-dir> --spec --status accepted`, or a later verdict "
        "replaced that one); a Change goes on only with the specification the human accepted"
    ]
