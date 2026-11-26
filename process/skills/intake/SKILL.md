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

1. Open the Change with the Core: `deltafuse new . --title "<short title>" --intent <intent>` (add `--route docs` or `--route ops` when the request is not code). The Core gives the Change id from the title's words (`CHG-<yyyymmdd>-<words>-<4 hex>`) and prints it with the Change's path; use that id and path from then on. It writes `change.yaml` and a `request.md` stub; do not write `change.yaml` yourself.
2. The intent is a label for people (`feature`, `bugfix`, `refactor`, `maintenance`, `documentation`, `unknown`); no gate reads it. Until Analyze closes it can be corrected with `deltafuse artifact write --kind change` (`fields: {"intent": "bugfix"}`). Whether the human is asked about the specification is the Core's fact: the difference `deltafuse new` started it from, and the claims of kind `expectation`.
3. Write the request with the Artifact Writer (`deltafuse artifact write --kind request`): every material statement of the sources one claim `{kind, text}`, and in the body a concise summary and a Provenance section. The Core numbers the claims `CR-001`, `CR-002`, ... and writes `request.md`; do not write it by hand. The fields and their values are the `form` the Core hands out with the requirement.
4. Each claim's kind is observation, expectation, constraint, or hypothesis. Preserve unknowns explicitly.
5. Do not invent acceptance criteria, technical design, capability routing, or spec references.
6. If the source is a repository file, name its path in the Provenance section and in the request's `sources` (`docs/intake/<file>.md`). Leave the file where it is: the Core moves it to `docs/archive/intake/` when it closes the Change, and already knows it is taken. A Fuseback report under `docs/intake/fuseback/` (`suspects.yaml`, `handoff.md`) is Fuseback's working file, not an intake source: cite it in `sources` like any source; the archive leaves it where it is, because Fuseback still reads it.

Later clarification is appended as a revision or superseding claim. Never silently rewrite an earlier claim.

## Gate

Every material input statement is represented by a claim or explicitly excluded. Product artifacts remain unread and unchanged.
