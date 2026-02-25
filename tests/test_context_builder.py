"""Unit tests for context builder helpers (no network calls)."""

import pytest

from app.analyzer.context_builder import (
    _find_primary_manifest,
    _find_readme,
    _token_estimate,
    _truncate,
)
from app.github.models import TreeEntry


def blob(path: str, size: int = 1000) -> TreeEntry:
    return TreeEntry(path=path, type="blob", size=size)


def tree(path: str) -> TreeEntry:
    return TreeEntry(path=path, type="tree")


# ── _find_readme ───────────────────────────────────────────────────────────────

def test_find_readme_root():
    entries = [blob("src/foo.py"), blob("README.md"), blob("docs/index.md")]
    r = _find_readme(entries)
    assert r is not None
    assert r.path == "README.md"


def test_find_readme_case_insensitive():
    entries = [blob("readme.rst")]
    r = _find_readme(entries)
    assert r is not None
    assert r.path == "readme.rst"


def test_find_readme_fallback_docs():
    entries = [blob("src/main.py"), blob("docs/index.md")]
    r = _find_readme(entries)
    assert r is not None
    assert r.path == "docs/index.md"


def test_find_readme_none():
    entries = [blob("src/main.py"), blob("CHANGELOG.md")]
    r = _find_readme(entries)
    assert r is None


# ── _find_primary_manifest ─────────────────────────────────────────────────────

def test_find_manifest_pyproject():
    entries = [blob("pyproject.toml"), blob("src/main.py")]
    m = _find_primary_manifest(entries)
    assert m is not None
    assert m.path == "pyproject.toml"


def test_find_manifest_prefers_pyproject_over_package_json():
    entries = [blob("package.json"), blob("pyproject.toml")]
    m = _find_primary_manifest(entries)
    assert m.path == "pyproject.toml"


def test_find_manifest_none():
    entries = [blob("src/main.py"), blob("README.md")]
    m = _find_primary_manifest(entries)
    assert m is None


# ── Token helpers ──────────────────────────────────────────────────────────────

def test_token_estimate():
    assert _token_estimate("abcd") == 1
    assert _token_estimate("a" * 400) == 100


def test_truncate_within_budget():
    text = "hello world"
    assert _truncate(text, 1000) == text


def test_truncate_cuts_long_text():
    text = "a" * 10000
    result = _truncate(text, 10)  # 10 tokens = 40 chars
    assert len(result) < len(text)
    assert result.endswith("[... truncated]")
