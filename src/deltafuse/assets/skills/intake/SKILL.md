---
name: intake
description: Normalize a raw feature, bug, document, log, or review note into an immutable DeltaFuse Change request without consulting product specification or code. Use only for the first lifecycle step.
---

# Intake

Create the immutable Change request.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Write only this step's artifacts (see Procedure). Do not write `src/**`. Do not auto-accept Decisions or merge.

## Context

Read only:

- the user's current raw request and explicitly named files under configured `paths.intake`;
- `.deltafuse/config.yaml` and `.deltafuse/lock.yaml` for paths and pinned versions;
- the Change/request schemas or templates bundled with this skill installation.

Do not read `docs/spec/**`, Decisions, other Changes/tasks, tests, or product code.

## Procedure

1. Allocate a stable `CHG-NNN-<slug>` identifier without reusing archived IDs.
2. Scaffold the Change with the Core: `deltafuse new . <change-id> --title "<short title>" --intent <intent>` (add `--route docs` or `--route ops` when the request is not code). It writes `change.yaml` and a `request.md` stub; do not write `change.yaml` yourself.
2a. The intent is `feature` unless the request reports existing behaviour that contradicts what was already agreed - a defect: `bugfix` (also `refactor`, `maintenance`, `documentation`, `unknown`). Until Intake closes it can be corrected with `deltafuse artifact write --kind change` (`fields: {"intent": "bugfix"}`); the `intake` gate records it and it cannot be changed afterwards. A bugfix skips Specify only while `docs/spec/**` stays byte-for-byte as it was at Intake; the Core compares the tree itself.
3. Write the prose of `request.md` below its frontmatter (keep the frontmatter as scaffolded): a concise summary, a Provenance section, and claim IDs `CR-001`, `CR-002`, … (three digits, not `CR-01`). `O1` / `E1` labels are allowed if that is how the claim was named.
4. Label each claim as observation, expectation, constraint, or hypothesis. Preserve unknowns explicitly. If a label was used as the ID (`O1`, `E1`), keep that ID.
5. Do not invent acceptance criteria, technical design, capability routing, or spec references.
6. If the source is a repository file, name its path in the request.md Provenance section and record it with `deltafuse artifact write --kind change --change <change-dir> --input <file.json>`, the file holding `{"target": "change.yaml", "fields": {"source/intake_refs": ["docs/intake/<file>.md"]}}` (put it under `.deltafuse/tmp/`). Leave the file where it is: the Core moves it to `docs/archive/intake/` when it closes the Change, and already knows it is taken. A Fuseback report under `docs/intake/fuseback/` (`suspects.yaml`, `handoff.md`) is Fuseback's working file, not an intake source: cite it by path in the Provenance section and in `source/intake_refs` like any source; the archive leaves it where it is, because Fuseback still reads it.

Later clarification is appended as a revision or superseding claim. Never silently rewrite an earlier claim.

## Gate

Every material input statement is represented by a claim or explicitly excluded. Product artifacts remain unread and unchanged.
