"""A Change with a known id (3.4 П6).

`deltafuse new --title` gives the id; a test whose assertions name the Change opens it through the
function `new` runs, with the id it names.
"""

from __future__ import annotations

from pathlib import Path


def open_change(root: Path | str, change_id: str, *, title: str = "", intent: str = "feature",
                route: str = "code") -> Path:
    from deltafuse.core.scaffold import scaffold_change

    return scaffold_change(Path(root), change_id, title=title or change_id, intent=intent, route=route)
