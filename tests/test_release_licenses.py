"""Unit tests for the release license collector; no network or package install needed."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = spec_from_file_location("release_collect_licenses", ROOT / "packaging" / "collect_licenses.py")
collector = module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(collector)


def test_lock_contains_all_pyside_distributions():
    locked = {collector.canonicalize_name(name): version
              for name, version in collector.read_lock()}
    assert locked["pyside6"] == "6.11.2"
    assert locked["pyside6-addons"] == "6.11.2"
    assert locked["pyside6-essentials"] == "6.11.2"
    assert locked["openpyxl"] == "3.1.5"


def test_license_names_include_british_spelling():
    for name in ("LICENSE", "LICENSE.txt", "LICENCE.rst", "COPYING", "NOTICE.md"):
        assert collector.is_license_file(PurePosixPath("package.dist-info") / name)
    assert not collector.is_license_file(PurePosixPath("module.py"))


def test_distribution_lookup_normalizes_pep503_names(monkeypatch):
    fake = SimpleNamespace(metadata={"Name": "PySide6_Addons"})
    monkeypatch.setattr(collector.metadata, "distributions", lambda: [fake])
    installed = collector.installed_distributions()
    assert installed["pyside6-addons"] is fake


def test_lock_rejects_non_pinned_or_duplicate_entries(tmp_path):
    invalid = tmp_path / "invalid.txt"
    invalid.write_text("requests>=2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="仅支持"):
        collector.read_lock(invalid)
    duplicate = tmp_path / "duplicate.txt"
    duplicate.write_text("PySide6_Addons==1\npyside6-addons==1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        collector.read_lock(duplicate)


@pytest.mark.parametrize("value", ["../secret", "/absolute/path", "a/../../secret"])
def test_record_paths_cannot_escape_destination(value):
    with pytest.raises(ValueError, match="不安全"):
        collector.safe_relative(value)
