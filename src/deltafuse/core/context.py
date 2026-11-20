"""Context contract and budget validation engine for DeltaFuse Change packages."""

from __future__ import annotations
import fnmatch
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence
import yaml
from deltafuse.core.config import config_section
from deltafuse.core.integrity import path_is_inside_repo
from deltafuse.core.product_layout import (  # noqa: F401 - re-exported: callers import them from here
    DEFAULT_CODE_ROOTS,
    configured_code_roots,
    posix_relpath,
    product_layout,
)


class ContextLinterError(Exception):
    """Raised when context contract or budget invariants are violated."""
    pass


class TokenizerUnavailableError(ContextLinterError):
    """Q0-2: a measured token count was required and could not be obtained.

    Raised instead of falling back to the heuristic, so a qualification run
    never reports a budget verdict backed by an estimate.
    """
    pass


# What a Worker reads of the Changes: their artifacts and evidence, never the Core's own records
# (`receipts.jsonl`, `manifests/`, `snapshots/` - small-llm-contract.md: receipts never enter the
# Worker's context; 3.4 П1 put them in the Change directory).
CHANGE_READ = (
    "docs/changes/*/*.md",
    "docs/changes/*/*.yaml",
    "docs/changes/*/slices/**",
    "docs/changes/*/tasks/**",
    "docs/changes/*/evidence/**",
    "docs/changes/*/reopened/**",
)

PHASE_CONTRACTS: dict[str, dict[str, list[str]]] = {
    "intake": {
        "allowed_read": ["docs/intake/**", *CHANGE_READ],
        "allowed_write": ["docs/changes/*/request.md", "docs/changes/*/change.yaml"],
    },
    "analyze": {
        "allowed_read": [
            "docs/changes/*/request.md",
            "docs/changes/*/change.yaml",
            "docs/spec/**",
            "docs/decisions/**",
            ".deltafuse/**",
        ],
        "allowed_write": [
            "docs/changes/*/routing.yaml",
            "docs/changes/*/analysis.md",
            "docs/changes/*/slices/**",
            "docs/changes/*/coverage.yaml",
            "docs/changes/*/change.yaml",
        ],
    },
    "specify": {
        "allowed_read": [
            "docs/changes/*/slices/**",
            "docs/changes/*/routing.yaml",
            "docs/spec/**",
            "docs/decisions/**",
        ],
        "allowed_write": [
            "docs/spec/**",
            "docs/changes/*/spec-delta.md",
            "docs/changes/*/change.yaml",
        ],
    },
    "decompose": {
        "allowed_read": [
            "docs/changes/*/slices/**",
            "docs/changes/*/spec-delta.md",
            "docs/spec/**",
        ],
        "allowed_write": [
            "docs/changes/*/tasks/**",
            "docs/changes/*/coverage.yaml",
            "docs/changes/*/change.yaml",
            # 3.4 П3: the whole suite the Core runs itself in `done` (the baseline at `decomposed`)
            "docs/changes/*/evidence/suite/**",
        ],
    },
    "declare": {
        "allowed_read": [
            "docs/changes/*/tasks/*",
            "docs/spec/**",
            "tests/**",
        ],
        "allowed_write": [
            "tests/**",
            "docs/changes/*/evidence/red/**",
            "docs/changes/*/evidence/suite/**",
            "docs/changes/*/coverage.yaml",
            "docs/changes/*/change.yaml",
        ],
    },
    "implement": {
        "allowed_read": [
            "docs/changes/*/tasks/*",
            "tests/**",
            "src/**",
        ],
        "allowed_write": [
            "src/**",
            "tests/**",
            "docs/changes/*/evidence/green/**",
            "docs/changes/*/evidence/suite/**",
            "docs/changes/*/coverage.yaml",
            "docs/changes/*/change.yaml",
            "docs/changes/*/tasks/*",
        ],
    },
    "verify": {
        "allowed_read": [
            *CHANGE_READ,
            "docs/spec/**",
            "tests/**",
        ],
        "allowed_write": [
            "docs/changes/*/verification.md",
            "docs/changes/*/evidence/verification/**",
            "docs/changes/*/evidence/suite/**",
            "docs/changes/*/coverage.yaml",
            "docs/changes/*/change.yaml",
            "docs/changes/*/tasks/*",
        ],
    },
}

CHANGE_ROUTES = frozenset({"code", "docs", "ops"})
DEFAULT_CHANGE_ROUTE = "code"
# Where a `code`-route Change keeps its code and tests when the product does not say
# (`workflow.code_roots` in .deltafuse/config.yaml). See code_write_globs.
DEFAULT_CODE_WRITE_GLOBS = DEFAULT_CODE_ROOTS
# Phases whose contracts name the code roots; the others work on docs/ only.
_CODE_ROOT_PHASES = frozenset({"declare", "implement", "verify"})
_ROUTE_TARGET_EVIDENCE = [
    "docs/changes/*/evidence/red/**",
    # 3.4 П3 (owner's decision 7): a docs/ops task's check file, which the Core runs by `workflow.tests.check`.
    "docs/changes/*/checks/**",
    "docs/changes/*/coverage.yaml",
    "docs/changes/*/change.yaml",
    "docs/changes/*/tasks/*",
]
_ROUTE_IMPLEMENT_EVIDENCE = [
    "docs/changes/*/evidence/green/**",
    "docs/changes/*/evidence/regression/**",
    "docs/changes/*/coverage.yaml",
    "docs/changes/*/change.yaml",
    "docs/changes/*/tasks/*",
]
_DOCS_WRITE_GLOBS = ["docs/spec/**", "CHANGELOG.md"]
_OPS_WRITE_GLOBS = ["deploy/**", "docs/ops/**", "ops/**"]
# Declare and Implement on a non-code route; any other (phase, route) uses PHASE_CONTRACTS.
_ROUTE_WRITE_GLOBS = {
    ("declare", "docs"): _DOCS_WRITE_GLOBS + _ROUTE_TARGET_EVIDENCE,
    ("declare", "ops"): _OPS_WRITE_GLOBS + _ROUTE_TARGET_EVIDENCE,
    ("implement", "docs"): _DOCS_WRITE_GLOBS + _ROUTE_IMPLEMENT_EVIDENCE,
    ("implement", "ops"): _OPS_WRITE_GLOBS + _ROUTE_IMPLEMENT_EVIDENCE,
}


def normalize_change_route(value: Any) -> str | None:
    """Return a valid Change route or None if missing/invalid."""
    if value is None or value == "":
        return None
    route = str(value).strip().lower()
    if route in CHANGE_ROUTES:
        return route
    return None


def load_change_route(change_path: Path | str) -> tuple[str, list[str]]:
    """SSOT is change.yaml `route`; routing.yaml may echo it. Missing means code."""
    errors: list[str] = []
    routes: dict[str, str | None] = {}
    for name in ("change.yaml", "routing.yaml"):
        file = Path(change_path) / name
        if not file.is_file():
            continue
        try:
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict) and "route" in data:
            routes[name] = normalize_change_route(data.get("route"))
            if routes[name] is None:
                errors.append(f"{name}: route must be one of {', '.join(sorted(CHANGE_ROUTES))}")
    change_route, routing_route = routes.get("change.yaml"), routes.get("routing.yaml")
    if change_route and routing_route and change_route != routing_route:
        errors.append(
            f"route mismatch: change.yaml has '{change_route}' but routing.yaml has '{routing_route}'"
        )
    return change_route or routing_route or DEFAULT_CHANGE_ROUTE, errors


def product_root_of(path: Path | str) -> Path | None:
    """The product a path belongs to: the nearest directory holding `.deltafuse/`."""
    cur = Path(path).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / ".deltafuse").is_dir():
            return candidate
    return None


def code_write_globs(product_root: Path | str | None = None) -> tuple[str, ...]:
    """Where a `code`-route Change reads and writes code and tests.

    `workflow.code_roots` when the product sets it, else `src/**` and `tests/**`. Fuse-Back on
    J03 (2026-10-08): a multi-module Maven repository keeps code and tests in
    `<module>/src/main/java` and `<module>/src/test/java`, so with the root globs alone no Change
    there passed `decomposed`; the key was accepted by validate-config and read by nothing.
    A module's code and tests sit under one glob (`svc/src/**`): Declare and Implement differ by
    tasks and `allowed_paths`, not by globs.
    """
    return configured_code_roots(product_root) or DEFAULT_CODE_WRITE_GLOBS


def _with_code_roots(globs: Sequence[str], phase: str, product_root: Path | str | None) -> list[str]:
    """The phase's globs with `src/**` and `tests/**` replaced by the product's code roots."""
    roots = configured_code_roots(product_root)
    if not roots or phase not in _CODE_ROOT_PHASES:
        return list(globs)
    out: list[str] = []
    for glob in globs:
        out.extend(roots if glob in DEFAULT_CODE_WRITE_GLOBS else [glob])
    return list(dict.fromkeys(out))


def is_product_code_path(rel_path: str, product_root: Path | str | None = None) -> bool:
    return matches_contract_globs(rel_path, code_write_globs(product_root))


# A04-01: without a tokenizer the Core estimates tokens from UTF-8 bytes with
# one constant. Calibrated 2026-09-21 on 281 files against nine tokenizer
# families (backlog/roadmap/tokenizer-calibration): the median per-file error
# is +0.9 % on the reference Qwen3.8 and within -9 % .. +10 % for every family.
# Bytes replaced A03-01's words x factor, whose per-file error was 18-25 %:
# words gave no rule for `.jsonl` (-82 %), overcounted YAML/JSON by 42 % and
# switched a whole file to the Cyrillic factor on a single letter. It is an
# estimate, not an upper bound; 64 000 is an orientation for a unit of work.
BYTES_PER_TOKEN = 3.75


def estimate_from_bytes(text: str) -> int:
    """A04-01 estimate: UTF-8 bytes / BYTES_PER_TOKEN, rounded up."""
    size = len(text.encode("utf-8"))
    return 0 if size == 0 else math.ceil(size / BYTES_PER_TOKEN)


# Q0-2: the heuristic coefficient table is versioned, because a change to it
# changes every budget verdict that was not measured by an endpoint.
HEURISTIC_ID = "a04-01"
TOKENIZE_URL_ENV = "DELTAFUSE_TOKENIZE_URL"
TOKENIZER_REQUIRED_ENV = "DELTAFUSE_TOKENIZER_REQUIRED"
MODE_ENDPOINT = "endpoint"
MODE_HEURISTIC = "heuristic"
_TRUTHY = frozenset({"1", "true", "yes", "on", "required"})


def tokenize_url() -> str:
    return os.environ.get(TOKENIZE_URL_ENV, "").strip()


def tokenizer_required() -> bool:
    """True when a measured count is mandatory and the heuristic is forbidden.

    Set by a qualification campaign. Outside one the heuristic remains the
    documented default; what is never allowed is not knowing which ran.
    """
    return os.environ.get(TOKENIZER_REQUIRED_ENV, "").strip().lower() in _TRUTHY


@dataclass(frozen=True)
class TokenCount:
    """One token count plus the mode that produced it."""

    tokens: int
    mode: str
    detail: str

    @property
    def measured(self) -> bool:
        return self.mode == MODE_ENDPOINT


def try_endpoint_token_count(text: str) -> int | None:
    """Optional llama-server POST /tokenize. Never uses chat completions (Q-004)."""
    url = tokenize_url()
    if not url:
        return None
    payload = json.dumps({"content": text}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        return None
    tokens = body.get("tokens") if isinstance(body, dict) else None
    if isinstance(tokens, list):
        return len(tokens)
    count = body.get("count") if isinstance(body, dict) else None
    if isinstance(count, int) and count >= 0:
        return count
    return None


# A required count waits for a silent tokenizer before refusing (TOKENIZER_REQUIRED_ENV only).
# ref-m02-366 (2026-10-11): the machine's loopback went silent for seconds to a minute, and a
# `check-gate` the Worker ran in the sandbox failed on it - the runner's own counts already wait.
TOKENIZER_RETRY_WAITS_S = (1, 2, 4, 8, 15, 30)
_sleep = time.sleep


def count_tokens(text: str) -> TokenCount:
    """Count tokens and name the mode that produced the number.

    Q0-2: the endpoint is tried first, exactly as before. What changed is that
    the outcome is reported instead of being indistinguishable from a
    heuristic estimate, and that `DELTAFUSE_TOKENIZER_REQUIRED` turns an
    unavailable endpoint into a refusal rather than a silent downgrade.
    """
    required = tokenizer_required()
    url = tokenize_url()
    if url:
        counted = try_endpoint_token_count(text)
        if counted is None and required:
            for wait in TOKENIZER_RETRY_WAITS_S:
                _sleep(wait)
                counted = try_endpoint_token_count(text)
                if counted is not None:
                    break
        if counted is not None:
            return TokenCount(counted, MODE_ENDPOINT, url)
        if required:
            raise TokenizerUnavailableError(
                f"tokenizer endpoint {url} did not answer and "
                f"{TOKENIZER_REQUIRED_ENV} forbids the heuristic fallback"
            )
    elif required:
        raise TokenizerUnavailableError(
            f"{TOKENIZER_REQUIRED_ENV} is set but {TOKENIZE_URL_ENV} is empty; "
            "a measured token count is mandatory for a qualification run"
        )
    # A04-01 does not depend on file type, so no path is taken.
    return TokenCount(estimate_from_bytes(text), MODE_HEURISTIC, f"{HEURISTIC_ID}:/{BYTES_PER_TOKEN}")


def read_text_for_count(path: Path) -> str:
    """A file's text for counting, whatever its encoding.

    Audit 2026-11-17 (FE-11): files were read as UTF-8 with `errors="ignore"`, so every byte
    that is not valid UTF-8 was dropped before it was counted - a windows-1251 source file of
    160 000 bytes read as 9 600 tokens. UTF-8 (with or without a BOM) and UTF-16 with a BOM are
    decoded as what they are. Any other text is decoded byte for byte (latin-1), which never
    fails and does not depend on the machine's locale: a letter of a single-byte code page
    becomes one two-byte character, as it would be in UTF-8. A file with NUL bytes is binary,
    not text a Worker reads, and keeps the old reading. Line endings count as one newline, as
    they did (a CRLF checkout of a file has the same budget).
    """
    return _decode_for_count(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")


def _decode_for_count(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    if b"\x00" in data:
        return data.decode("utf-8", errors="ignore")
    return data.decode("latin-1")


def count_files_tokens(files: list[Path]) -> tuple[int, dict[str, Any]]:
    """Sum tokens over unique existing files and report how they were counted.

    The receipt is the point of the function: a total on its own does not say
    whether it can be compared with a total from another machine.
    """
    total = 0
    seen: set[Path] = set()
    modes: set[str] = set()
    details: set[str] = set()
    for f in files:
        try:
            resolved = f.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        try:
            content = read_text_for_count(resolved)
        except OSError:
            continue
        counted = count_tokens(content)
        total += counted.tokens
        modes.add(counted.mode)
        details.add(counted.detail)
    return total, token_count_receipt(modes, details, files=len(seen))


def tokenizer_config() -> dict[str, Any]:
    """How this process is configured to count, independent of what it counted."""
    return {
        "endpoint": tokenize_url() or None,
        "required": tokenizer_required(),
        "heuristic": HEURISTIC_ID,
    }


def token_count_receipt(
    modes: Iterable[str] = (),
    details: Iterable[str] = (),
    *,
    files: int | None = None,
) -> dict[str, Any]:
    """The counting mode as a receipt field, comparable between runs.

    `mode` is `endpoint` only when every file was measured; a run that mixed a
    live endpoint with the heuristic is `mixed` and is not comparable with a
    fully measured one. Counting nothing is `unknown`, never a configured mode
    reported as if it had run — that assumption is the defect being removed.
    """
    observed = sorted({m for m in modes if m})
    if not observed:
        mode = "unknown"
    elif len(observed) == 1:
        mode = observed[0]
    else:
        mode = "mixed"
    receipt: dict[str, Any] = {
        "mode": mode,
        "measured": mode == MODE_ENDPOINT,
        "detail": sorted({d for d in details if d}),
    }
    receipt.update(tokenizer_config())
    if files is not None:
        receipt["files_counted"] = files
    return receipt


def validate_context_budget(
    context_budget: dict[str, Any],
    files: list[Path],
    repo_root: Path | None = None,
) -> list[str]:
    """Validates that loaded files do not exceed max_tokens and max_files constraints.

    Missing paths and paths outside *repo_root* are errors, not silent skips.
    Duplicate paths are counted once for budget limits.
    """
    errors: list[str] = []
    max_files = context_budget.get("max_files")
    max_tokens = context_budget.get("max_tokens")
    root = repo_root.resolve() if repo_root is not None else None
    unique_files: list[Path] = []
    seen: set[Path] = set()

    for f in files:
        try:
            resolved = f.resolve()
        except OSError as ex:
            errors.append(f"Invalid path '{f}': {ex}")
            continue
        if root is not None and not path_is_inside_repo(resolved, root):
            errors.append(
                f"Path traversal forbidden: '{f}' is outside repository root"
            )
            continue
        if not resolved.is_file():
            errors.append(f"Referenced file does not exist: '{f}'")
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        unique_files.append(resolved)

    return errors + _budget_errors(max_files, max_tokens, len(unique_files), unique_files)


def _budget_errors(
    max_files: Any,
    max_tokens: Any,
    files_loaded: int,
    counted_files: list[Path],
    sections: dict[Path, set[str]] | None = None,
) -> list[str]:
    """The max_files and max_tokens verdicts. A file in `sections` counts only those requirements."""
    errors: list[str] = []
    if max_files is not None and files_loaded > max_files:
        errors.append(
            f"Context budget exceeded: {files_loaded} files loaded, "
            f"maximum allowed is {max_files}"
        )
    if max_tokens is not None:
        sections = sections or {}
        estimated, _ = count_files_tokens([f for f in counted_files if f not in sections])
        for f in counted_files:
            if f in sections:
                text = anchored_sections(f, sections[f])
                if text is None:  # an anchor the file does not hold: the whole file, as before
                    estimated += count_files_tokens([f])[0]
                else:
                    estimated += count_tokens(text).tokens
        if estimated > max_tokens:
            errors.append(
                f"Context budget exceeded: estimated {estimated} tokens loaded, "
                f"maximum allowed is {max_tokens}"
            )
    return errors


DEFAULT_TASK_BUDGET = {"max_tokens": 64000, "max_files": 24}


def matches_contract_globs(rel_path: str, globs: Sequence[str]) -> bool:
    """True if *rel_path* matches any PHASE_CONTRACTS glob (fnmatch, POSIX slashes)."""
    rel = posix_relpath(rel_path)
    for raw in globs:
        pattern = raw.replace("\\", "/")
        if fnmatch.fnmatch(rel, pattern):
            return True
    return False


def phase_allowed_paths(phase: str, kind: str, product_root: Path | str | None = None) -> list[str]:
    contract = PHASE_CONTRACTS.get(phase)
    if not contract:
        return []
    key = "allowed_read" if kind == "read" else "allowed_write"
    return _with_code_roots(contract.get(key) or [], phase, product_root)


def phase_write_globs(
    phase: str,
    route: str = DEFAULT_CHANGE_ROUTE,
    product_root: Path | str | None = None,
) -> list[str]:
    """Write globs for Declare/Implement evidence and task allowed_paths (RM-021)."""
    globs = _ROUTE_WRITE_GLOBS.get((phase, normalize_change_route(route) or DEFAULT_CHANGE_ROUTE))
    return list(globs) if globs is not None else phase_allowed_paths(phase, "write", product_root)


def task_write_globs(
    route: str = DEFAULT_CHANGE_ROUTE, product_root: Path | str | None = None
) -> list[str]:
    """Declared task allowed_paths follow the Change route (code default)."""
    return phase_write_globs("declare", route, product_root) + phase_write_globs(
        "implement", route, product_root
    )


def validate_paths_against_globs(
    rel_paths: Iterable[str],
    globs: Sequence[str],
    *,
    label: str,
) -> list[str]:
    errors: list[str] = []
    for raw in rel_paths:
        if not isinstance(raw, str) or not raw:
            continue
        if not matches_contract_globs(raw, globs):
            errors.append(f"{label}: '{raw}' is outside the phase contract")
    return errors


def path_is_listed(rel_path: str, listed: Sequence[str]) -> bool:
    rel = posix_relpath(rel_path)
    for item in listed:
        if not isinstance(item, str):
            continue
        listed_posix = posix_relpath(item)
        if rel == listed_posix or fnmatch.fnmatch(rel, listed_posix):
            return True
    return False


_HEADING = re.compile(r"^(#{1,6})\s")


def anchored_sections(path: Path, anchors: set[str]) -> str | None:
    """The part of a spec module a TASK reads for these requirement anchors: the module's preamble (title,
    code roots) and each anchored requirement's section, from its heading to the next heading of the same or a
    higher level. None when some anchor has no heading in the file.

    The implement skill reads "exact spec references", not the module: a module Fuseback writes holds every
    characterized requirement of a capability (hundreds), so counting all of it put any task that cites one of
    them over the budget however the task was split.
    """
    try:
        lines = read_text_for_count(path).splitlines()
    except OSError:
        return None
    first = next((i for i, line in enumerate(lines)
                  if i and (m := _HEADING.match(line)) and len(m.group(1)) >= 2), len(lines))
    parts = ["\n".join(lines[:first])]
    for anchor in sorted(anchors):
        heading = re.compile(r"^(#{1,6})\s+" + re.escape(anchor) + r"(?=\s|$)")
        start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
        if start is None:
            return None
        level = len(heading.match(lines[start]).group(1))
        end = next((i for i in range(start + 1, len(lines))
                    if (m := _HEADING.match(lines[i])) and len(m.group(1)) <= level), len(lines))
        parts.append("\n".join(lines[start:end]))
    return "\n".join(parts)


def product_task_budget(repo_root: Path) -> dict[str, int]:
    """The product's task budget: `context.max_tokens` / `context.max_files` of
    `.deltafuse/config.yaml`, else DEFAULT_TASK_BUDGET.

    Audit 2026-11-16 (df-evidence #11): the decomposed gate read the ceiling from the task's own
    `context_budget`, which the Worker writes, so raising it to 10 million tokens passed any task.
    The ceiling is the product's; the task's field only repeats it.
    """
    budget = dict(DEFAULT_TASK_BUDGET)
    section = config_section(repo_root, "context")
    for key in ("max_tokens", "max_files"):
        value = section.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            budget[key] = value
    return budget


def _glob_files(root: Path, pattern: str) -> list[str]:
    """Existing files under *root* an allowed_paths glob lists (`path_is_listed`), POSIX, sorted.

    What is a file of the product and what is a cache or a build product is the layout's to say
    (core/product_layout.py): the budget skipped every directory named `build` or `target`, so a
    package of that name counted nothing (audit 2026-11-17, S2)."""
    return product_layout(root).glob(pattern)


def validate_task_context_budget(
    context_budget: dict[str, Any],
    spec_refs: Sequence[Any],
    allowed_paths: Sequence[Any],
    repo_root: Path,
) -> list[str]:
    """Budget for a TASK: spec_refs must exist; allowed_paths may be future writes. A spec_ref with an anchor
    counts the anchored requirement (anchored_sections); one without, or a file the task may write, counts whole."""
    errors: list[str] = []
    max_files = context_budget.get("max_files")
    max_tokens = context_budget.get("max_tokens")
    root = repo_root.resolve()
    unique_declared: list[Path] = []
    unique_existing: list[Path] = []
    seen: set[Path] = set()
    anchors: dict[Path, set[str]] = {}
    whole: set[Path] = set()

    def consider(raw: Any, *, must_exist: bool) -> None:
        if not isinstance(raw, str) or not raw:
            return
        file_part = raw.split("#", 1)[0]
        try:
            resolved = (root / file_part).resolve()
        except OSError as ex:
            errors.append(f"Invalid path '{file_part}': {ex}")
            return
        if not path_is_inside_repo(resolved, root):
            errors.append(
                f"Path traversal forbidden: '{file_part}' is outside repository root"
            )
            return
        anchor = raw.split("#", 1)[1] if "#" in raw else ""
        if anchor and must_exist:
            anchors.setdefault(resolved, set()).add(anchor)
        else:
            whole.add(resolved)
        if resolved in seen:
            return
        seen.add(resolved)
        unique_declared.append(resolved)
        if resolved.is_file():
            unique_existing.append(resolved)
        elif must_exist:
            errors.append(f"Referenced file does not exist: '{file_part}'")

    for sref in spec_refs:
        consider(sref, must_exist=True)
    for apath in allowed_paths:
        if isinstance(apath, str) and any(ch in apath for ch in "*?["):
            # Audit 2026-11-16 (df-evidence #11): a glob counted as one file of zero tokens
            # however much it covered (`src/**`). It counts the existing files it lets the task
            # touch, matched the way the leash matches allowed_paths.
            for rel in _glob_files(root, apath):
                consider(rel, must_exist=False)
            continue
        consider(apath, must_exist=False)

    sections = {f: a for f, a in anchors.items() if f not in whole}
    return errors + _budget_errors(max_files, max_tokens, len(unique_declared), unique_existing, sections)
