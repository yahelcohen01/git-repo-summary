import pytest

from app.analyzer.file_scorer import score_file


def test_readme_scores_highest():
    assert score_file("README.md", 1000, None) == 100


def test_readme_case_insensitive():
    assert score_file("readme.md", 1000, None) == 100


def test_manifest_scores_high():
    s = score_file("pyproject.toml", 500, None)
    assert s >= 85  # 90 base, root depth=0


def test_entry_point_score():
    s = score_file("main.py", 2000, "Python")
    assert s >= 80


def test_test_file_scores_lower():
    s = score_file("tests/test_foo.py", 1000, "Python")
    assert s <= 30


def test_source_file_in_src_dir():
    s = score_file("src/utils.py", 3000, "Python")
    assert 45 <= s <= 70


def test_depth_reduces_score():
    shallow = score_file("app/config.py", 1000, None)
    deep = score_file("app/very/deep/nested/config.py", 1000, None)
    assert shallow > deep


def test_large_file_penalty():
    small = score_file("src/utils.py", 1000, None)
    large = score_file("src/utils.py", 80_000, None)
    assert small > large


def test_repo_language_bonus():
    without = score_file("src/foo.go", 1000, None)
    with_bonus = score_file("src/foo.go", 1000, "Go")
    assert with_bonus > without


def test_score_never_below_five():
    # Very deep path, large file
    s = score_file("a/b/c/d/e/f/g/h/i.py", 90_000, None)
    assert s >= 5
