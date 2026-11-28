"""The error of a dependency cycle among tasks (the decomposed gate orders them, gates._stable_topological)."""

from __future__ import annotations

class DependencyCycleError(Exception):
    """Raised when a circular dependency is detected in tasks or slices."""
    def __init__(self, cycle_nodes: list[str]):
        chain = " -> ".join(cycle_nodes)
        super().__init__(f"Circular dependency detected among nodes: {chain}")
        self.cycle_nodes = cycle_nodes
