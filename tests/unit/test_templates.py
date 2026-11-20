from pathlib import Path
import yaml
from deltafuse.core.schemas import SchemaRegistry
from deltafuse.core.frontmatter import parse_frontmatter


def test_decision_template_valid(templates_dir: Path, registry: SchemaRegistry):
    dec_file = templates_dir / "docs" / "decisions" / "DEC-0000-template.md"
    assert dec_file.exists()
    content = dec_file.read_text(encoding="utf-8")
    metadata, body = parse_frontmatter(content)
    assert registry.validate("decision", metadata) == []
    assert len(body.strip()) > 0

def test_spec_readme_ears_alongside_rfc2119(templates_dir: Path):
    """RM-031 / PP-04: product spec guide uses EARS with RFC 2119, not .kiro files."""
    text = (templates_dir / "docs" / "spec" / "README.md").read_text(encoding="utf-8")
    assert "RFC 2119" in text
    assert "WHEN [trigger] THE SYSTEM SHALL [behavior]" in text
    assert "EARS is phrasing" in text
    assert "Do not add `.kiro/`" in text
    assert "Cucumber" in text


def test_capabilities_template_valid(templates_dir: Path, registry: SchemaRegistry):
    cap_file = templates_dir / "docs" / "spec" / "_capabilities.yaml"
    assert cap_file.exists()
    with open(cap_file, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    assert registry.validate("capability", data) == []
