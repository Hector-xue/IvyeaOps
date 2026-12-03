"""两个审计的任务目录：从 ~/.hermes/ivyea-ops-data 归位到 data_dir（复制、旧目录保留、幂等）。"""
from __future__ import annotations

from app.core import audit_paths


def _legacy(tmp_path, monkeypatch):
    legacy = tmp_path / "hermes" / "ivyea-ops-data"
    monkeypatch.setattr(audit_paths, "LEGACY_DATA_ROOT", legacy)
    job = legacy / "ad-audits" / "20261202-abc"
    job.mkdir(parents=True)
    (job / "meta.json").write_text('{"id": "20261202-abc"}', encoding="utf-8")
    return legacy


def test_copies_history_and_keeps_the_old_dir(tmp_path, monkeypatch):
    legacy = _legacy(tmp_path, monkeypatch)
    monkeypatch.setenv("IVYEA_OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("IVYEA_OPS_AD_AUDIT_ROOT", raising=False)

    root = audit_paths.audit_root("ad-audits", "IVYEA_OPS_AD_AUDIT_ROOT")

    assert root == tmp_path / "data" / "ad-audits"
    assert (root / "20261202-abc" / "meta.json").read_text(encoding="utf-8") == '{"id": "20261202-abc"}'
    assert (legacy / "ad-audits" / "20261202-abc" / "meta.json").exists()      # 旧目录原样保留

    # 幂等：迁过一次后，用户在新目录删掉的任务不会被旧目录再补回来
    (root / "20261202-abc" / "meta.json").unlink()
    audit_paths.audit_root("ad-audits", "IVYEA_OPS_AD_AUDIT_ROOT")
    assert not (root / "20261202-abc" / "meta.json").exists()


def test_explicit_env_dir_is_used_as_is_without_migration(tmp_path, monkeypatch):
    _legacy(tmp_path, monkeypatch)
    target = tmp_path / "custom"
    monkeypatch.setenv("IVYEA_OPS_AD_AUDIT_ROOT", str(target))

    root = audit_paths.audit_root("ad-audits", "IVYEA_OPS_AD_AUDIT_ROOT")

    assert root == target and root.is_dir()
    assert list(root.iterdir()) == []


def test_fresh_install_without_legacy_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_paths, "LEGACY_DATA_ROOT", tmp_path / "nothing-here")
    monkeypatch.setenv("IVYEA_OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("IVYEA_OPS_ASIN_AUDIT_ROOT", raising=False)

    root = audit_paths.audit_root("amazon-audits", "IVYEA_OPS_ASIN_AUDIT_ROOT")

    assert root == tmp_path / "data" / "amazon-audits" and root.is_dir()
