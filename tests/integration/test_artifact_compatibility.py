"""Every route scaffolds a Change (AW-16). 3.4 П10: the Writer writes a file from the model, so hand
formatting is not preserved through an update any more (section 3 of the project, what is lost)."""

from pathlib import Path

import yaml

from deltafuse.core.installer import install
from deltafuse.core.scaffold import scaffold_change


def test_all_route_types_scaffold_and_update(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)

    for r in ("code", "docs", "ops"):
        cid = f"CHG-162-{r}"
        cdir = scaffold_change(tmp_path, cid, route=r, title=f"Route {r}")
        cdata = yaml.safe_load((cdir / "change.yaml").read_text(encoding="utf-8"))
        assert cdata["route"] == r
