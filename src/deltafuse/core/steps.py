"""Machine contract for the seven lifecycle steps (kernel, no LLM)."""

from __future__ import annotations

STEP_CONTRACTS: dict[str, dict[str, str]] = {
    "intake": {"skill": "intake", "gate": "intake", "phase": "intake"},
    "analyze": {"skill": "analyze", "gate": "analyzed", "phase": "analyze"},
    "specify": {"skill": "specify", "gate": "specified", "phase": "specify"},
    "decompose": {"skill": "decompose", "gate": "decomposed", "phase": "decompose"},
    "declare": {"skill": "declare", "gate": "declared", "phase": "declare"},
    "implement": {"skill": "implement", "gate": "implemented", "phase": "implement"},
    "verify": {"skill": "verify", "gate": "converged", "phase": "verify"},
}
