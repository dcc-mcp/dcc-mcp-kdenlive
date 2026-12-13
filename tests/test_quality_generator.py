import importlib.util
import json
import shutil
from pathlib import Path


def test_quality_generator_preserves_committed_skill(tmp_path):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "isolated_quality_generator", root / "tools/generate_skills.py"
    )
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    package = tmp_path / "package"
    package.mkdir()
    shutil.copyfile(root / "src/dcc_mcp_kdenlive/quality.py", package / "quality.py")
    generator.PACKAGE = package
    generator.GROUPS = {"quality": generator.GROUPS["quality"]}
    generator.generate()
    generated = package / "skills/kdenlive-quality"
    committed = root / "src/dcc_mcp_kdenlive/skills/kdenlive-quality"
    assert json.loads((generated / "tools.yaml").read_text()) == json.loads(
        (committed / "tools.yaml").read_text()
    )
    assert generator.QUALITY_GUIDANCE in (generated / "SKILL.md").read_text()
    assert generator.QUALITY_GUIDANCE in (committed / "SKILL.md").read_text()
    assert sorted(x.name for x in (package / "skills").iterdir()) == ["kdenlive-quality"]
    manifest = json.loads((committed / "tools.yaml").read_text())["tools"][0]
    assert manifest["name"] == "verify_render_output"
    assert manifest["annotations"]["read_only_hint"] is True
    assert manifest["annotations"]["destructive_hint"] is False
