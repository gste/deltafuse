"""A Change that needs a capability the catalog lacks must be analysable.

Before q8 it was not: routing refuses a name the catalog does not hold, and
`docs/spec/**` is writable only in Specify - after the `analyzed` gate. The
only legal move in Analyze was to route into an existing capability, which is
what M02 run 1 did before failing every downstream check
(backlog/roadmap/runs-2026-09-23).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from deltafuse.core.capability import (
    CapabilityError,
    draft_capabilities,
    propose_capability,
)
from deltafuse.core.context import PHASE_CONTRACTS
from deltafuse.core.integrity import load_capability_catalog, validate_catalog_capability_specs
from deltafuse.core.leash import structural_kind

CATALOG = """schema_version: 3
domains:
  security:
    summary: Security controls
    capabilities:
      ratelimit:
        summary: Token-bucket rate limiter
        spec:
          - docs/spec/security/ratelimit.md
        status: active
        type: supporting
"""



def _change(root, change_id: str = "CHG-900") -> Path:
    """The Change a proposal is recorded for (3.4 П1: `capability propose --change`)."""
    from pathlib import Path as _P

    found = sorted(_P(root).glob("docs/changes/*/change.yaml"))
    if found:
        return found[0].parent
    change = _P(root) / "docs" / "changes" / change_id
    change.mkdir(parents=True, exist_ok=True)
    (change / "change.yaml").write_text(f"id: {change_id}\n", encoding="utf-8")
    return change


@pytest.fixture()
def product(tmp_path: Path) -> Path:
    spec = tmp_path / "docs" / "spec"
    (spec / "security").mkdir(parents=True)
    (spec / "_capabilities.yaml").write_text(CATALOG, encoding="utf-8")
    (spec / "security" / "ratelimit.md").write_text(
        "# security.ratelimit\n\n## REQ-RL-01 Consume\n\nIt limits.\n", encoding="utf-8"
    )
    return tmp_path


def test_the_worker_never_gets_the_catalog_in_its_envelope():
    """The catalog is the human's file. The Core writes the draft, not the Worker."""
    for phase, contract in PHASE_CONTRACTS.items():
        assert "docs/spec/_capabilities.yaml" not in contract["allowed_write"], phase


def test_a_proposed_capability_is_a_draft(product: Path):
    written = propose_capability(
        product,
        "monitoring.usage_stats",
        summary="Counters of accepted and rejected calls",
        spec="docs/spec/monitoring/usage_stats.md",
        code_roots=["src/monitoring"], change=_change(product)
    )
    assert written == {
        "capability": "monitoring.usage_stats",
        "status": "draft",
        "spec": "docs/spec/monitoring/usage_stats.md",
        "path": "docs/spec/_capabilities.yaml",
    }
    catalog = yaml.safe_load((product / "docs/spec/_capabilities.yaml").read_text(encoding="utf-8"))
    entry = catalog["domains"]["monitoring"]["capabilities"]["usage_stats"]
    assert entry["status"] == "draft"
    assert entry["code_roots"] == ["src/monitoring"]
    # The existing catalog is untouched.
    assert catalog["domains"]["security"]["capabilities"]["ratelimit"]["status"] == "active"
    assert draft_capabilities(product, ["monitoring.usage_stats", "security.ratelimit"]) == [
        "monitoring.usage_stats"
    ]


def test_routing_accepts_a_draft_whose_spec_specify_has_not_written_yet(product: Path):
    propose_capability(
        product,
        "monitoring.usage_stats",
        summary="Counters",
        spec="docs/spec/monitoring/usage_stats.md", change=_change(product)
    )
    catalog, errors = load_capability_catalog(product)
    assert errors == []
    # The spec file does not exist yet - that is the point of a draft.
    assert not (product / "docs/spec/monitoring/usage_stats.md").exists()
    assert validate_catalog_capability_specs(catalog, product, ["monitoring.usage_stats"]) == []
    # An active capability still has to have its spec on disk.
    assert validate_catalog_capability_specs(catalog, product, ["security.ratelimit"]) == []
    assert validate_catalog_capability_specs(catalog, product, ["security.nope"]) != []


def test_a_proposal_is_refused_when_it_is_not_a_proposal(product: Path):
    with pytest.raises(CapabilityError, match="already exists"):
        propose_capability(product, "security.ratelimit", summary="again", spec="docs/spec/x.md", change=_change(product))
    with pytest.raises(CapabilityError, match="<domain>.<capability>"):
        propose_capability(product, "ratelimit", summary="s", spec="docs/spec/x.md", change=_change(product))
    with pytest.raises(CapabilityError, match="under docs/spec/"):
        propose_capability(product, "a.b", summary="s", spec="src/a/b.py", change=_change(product))
    with pytest.raises(CapabilityError, match="one-line summary"):
        propose_capability(product, "a.b", summary="  ", spec="docs/spec/a/b.md", change=_change(product))


def test_the_core_write_leaves_the_digest_that_vouches_for_it(product: Path):
    """The guard knows a `capability propose` the way it knows `deltafuse state`."""
    from deltafuse.core.leash import vouched_digests

    propose_capability(
        product, "monitoring.usage_stats", summary="Counters", spec="docs/spec/monitoring/usage_stats.md", change=_change(product)
    )
    written = hashlib.sha256(
        (product / "docs/spec/_capabilities.yaml").read_bytes()
    ).hexdigest()
    assert written in vouched_digests(product).get("docs/spec/_capabilities.yaml", set())

    from deltafuse.core.receipts import catalog_key, entry_digest, records

    [record] = records(_change(product))
    assert record["kind"] == "capability" and record["act"]["name"] == "monitoring.usage_stats"
    catalog = yaml.safe_load((product / "docs/spec/_capabilities.yaml").read_text(encoding="utf-8"))
    entry = catalog["domains"]["monitoring"]["capabilities"]["usage_stats"]
    # 3.4 П1: the record vouches for its own entry, not only for the file as it wrote it.
    assert record["paths"][catalog_key("monitoring.usage_stats")] == entry_digest(entry)

    # The catalog is not a Writer artifact: a human edits it, and that is not
    # a Worker violation.
    assert structural_kind("docs/spec/_capabilities.yaml") is None


def test_a_slice_may_cite_the_spec_a_draft_promises(product: Path):
    """M02 runs 1 and 3 stopped here: the model proposed drafts correctly, then the
    `analyzed` gate refused every slice for citing a spec Specify has not written."""
    from deltafuse.core.integrity import draft_spec_files, validate_spec_ref

    propose_capability(
        product,
        "monitoring.usage_stats",
        summary="Counters of accepted and rejected calls",
        spec="docs/spec/monitoring/usage_stats.md", change=_change(product)
    )
    drafts = draft_spec_files(product)
    assert drafts == {"docs/spec/monitoring/usage_stats.md"}

    ref = "docs/spec/monitoring/usage_stats.md#REQ-MON-01"
    assert "does not exist" in (validate_spec_ref(ref, product) or "")
    assert validate_spec_ref(ref, product, drafts=drafts) is None
    # The allowance is for the draft's own file, nothing else that is missing.
    other = "docs/spec/monitoring/other.md#REQ-X-01"
    assert "does not exist" in (validate_spec_ref(other, product, drafts=drafts) or "")


def test_the_allowance_ends_when_the_human_accepts_the_capability(product: Path):
    from deltafuse.core.integrity import draft_spec_files, validate_spec_ref

    propose_capability(
        product, "monitoring.usage_stats", summary="Counters", spec="docs/spec/monitoring/usage_stats.md", change=_change(product)
    )
    catalog = product / "docs/spec/_capabilities.yaml"
    catalog.write_text(catalog.read_text(encoding="utf-8").replace("status: draft", "status: active"), encoding="utf-8")
    drafts = draft_spec_files(product)
    assert drafts == frozenset()
    assert validate_spec_ref("docs/spec/monitoring/usage_stats.md#REQ-MON-01", product, drafts=drafts)


def test_the_writer_accepts_a_slice_citing_the_spec_a_draft_promises(product: Path):
    """F9: the gate side learned about drafts (check_gate passes
    drafts=draft_spec_files) but the Artifact Writer did not, so Analyze could not
    write the slice the whole propose flow exists for. The refusal named
    spec-delta.md as the escape - a Specify artifact that does not exist in
    Analyze and is outside its write scope - so `analyzed` could never close."""
    from deltafuse.core.model import reference_problems

    propose_capability(
        product,
        "monitoring.usage_stats",
        summary="Counters of accepted and rejected calls",
        spec="docs/spec/monitoring/usage_stats.md", change=_change(product)
    )
    change_dir = product / "docs" / "changes" / "CHG-201"
    (change_dir / "slices").mkdir(parents=True)

    class Result:  # the spec references of the model's check at write (3.4 П10)
        def __init__(self, found):
            self.diagnostics = [p for p in found if p.path.startswith("/spec_refs")]
            self.valid = not self.diagnostics

    def refs(*spec_refs: str):
        return Result(reference_problems("slice", change_dir, product, "system.core", {
            "id": "system.core", "change": "CHG-201", "primary_capability": "monitoring.usage_stats", "claims": ["CR-001"],
            "spec_refs": list(spec_refs), "depends_on": [],
        }))

    promised = refs("docs/spec/monitoring/usage_stats.md")
    assert [d.message for d in promised.diagnostics] == []
    assert promised.valid

    # The allowance is the draft's own promised file, not any missing spec.
    other = refs("docs/spec/monitoring/other.md")
    assert not other.valid
    assert any("does not exist" in d.message for d in other.diagnostics)

    # An existing spec is still fine, and still required once the draft is gone.
    assert refs("docs/spec/security/ratelimit.md").valid
    catalog = product / "docs/spec/_capabilities.yaml"
    catalog.write_text(
        catalog.read_text(encoding="utf-8").replace("status: draft", "status: active"),
        encoding="utf-8",
    )
    assert not refs("docs/spec/monitoring/usage_stats.md").valid


def test_proposing_does_not_wait_on_a_capability_only_the_human_can_accept(
    tmp_path: Path, repo_root: Path
):
    """F10: reaching `specification-proposed` required the whole `specified` gate,
    `_draft_capability_errors` included - and the only fix for that one is a human
    hand edit of `docs/spec/_capabilities.yaml`. `decide --spec` in turn requires
    `specification-proposed`, so neither side could move first, while `next --json`
    kept reporting selected.kind "ready" with halt null and specify/SKILL.md told
    the Worker to fix the listed errors and run it again."""
    from deltafuse.core.frontmatter import parse_frontmatter
    from deltafuse.core.fsm import check_gate
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-104", title="Draft capability")
        .step_intake()
        .step_analyze()
    )
    builder._core_advance("analyzed")
    propose_capability(
        tmp_path,
        "monitoring.usage_stats",
        summary="Counters of accepted and rejected calls",
        spec="docs/spec/monitoring/usage_stats.md", change=_change(tmp_path)
    )

    # Route the Change into the draft the Worker just proposed, and write the spec
    # file the draft promised - Specify's job, and the reason it was proposed.
    routing_file = builder.change_dir / "routing.yaml"
    routing = yaml.safe_load(routing_file.read_text(encoding="utf-8"))
    for claim in routing["claims"].values():
        claim["primary_capability"] = "monitoring.usage_stats"
    routing_file.write_text(yaml.safe_dump(routing), encoding="utf-8")
    ref = "docs/spec/monitoring/usage_stats.md#REQ-MON-01"
    # 3.4 П10: a slice is named by its capability, so the rerouted claims make the draft's slice.
    old_slice = builder.change_dir / "slices" / "system.core.md"
    meta, body = parse_frontmatter(old_slice.read_text(encoding="utf-8"))
    old_slice.unlink()
    meta["id"] = "monitoring.usage_stats"
    meta["spec_refs"] = [ref]
    (builder.change_dir / "slices" / "monitoring.usage_stats.md").write_text(
        f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8"
    )
    spec_dir = tmp_path / "docs" / "spec" / "monitoring"
    spec_dir.mkdir(parents=True, exist_ok=True)
    (spec_dir / "usage_stats.md").write_text(
        "# monitoring.usage_stats\n\n## REQ-MON-01 Counters\n\nTHE SYSTEM SHALL count.\n",
        encoding="utf-8",
    )
    (builder.change_dir / "spec-delta.md").write_text(
        f"---\nchange: {builder.change_id}\n"
        f"added: [{ref}]\nmodified: []\nremoved: []\n---\n\n# Spec Delta\n",
        encoding="utf-8",
    )

    # The Worker can hand the specification to the Human Gate: every slice specified, the delta
    # through the machine checks - the draft does not stand in front of the human (3.4 П9).
    from deltafuse.core.gates import Ctx, first_unmet

    builder.specify_slices()
    assert first_unmet(Ctx(builder.change_dir)).id == "specified.verdict"

    # ...and the gate the human is being asked to close still refuses while the
    # capability is a draft. Only the human's catalog edit lifts that, and it is
    # checked again at `converged`.
    errs = check_gate(builder.change_dir, "specified")
    assert any("still a draft" in e for e in errs), errs
