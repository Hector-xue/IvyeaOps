"""Desktop builds have to retain runtime-selected adapters, even without keys."""
from pathlib import Path
from app.services.selection import sources


def test_desktop_packages_cover_dynamic_selection():
    root = Path(__file__).resolve().parents[2]
    recipe = (root / ".github/workflows/release.yml").read_text()
    assert '"--collect-submodules","app.services.selection"' in recipe
    assert "--collect-submodules app.services.selection" in recipe
    for key, spec in sources.REGISTRY.items():
        assert recipe.count(spec.module) >= 2
        assert getattr(sources._module(key), spec.session_class)
    assert "find_spec(spec.module)" in (root / "server/ivyeaops_server.py").read_text()
