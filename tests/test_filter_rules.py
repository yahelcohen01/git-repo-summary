import pytest

from app.analyzer.filter_rules import is_minified, should_skip


@pytest.mark.parametrize("path,size,expected", [
    # Dependency dirs
    ("node_modules/lodash/index.js", 1000, True),
    ("vendor/bundle/ruby/gems/foo.rb", 500, True),
    (".venv/lib/python3.11/site.py", 200, True),
    # Lock files
    ("package-lock.json", 50000, True),
    ("yarn.lock", 10000, True),
    ("poetry.lock", 5000, True),
    ("go.sum", 2000, True),
    # Binary extensions
    ("assets/logo.png", 2000, True),
    ("fonts/icon.woff2", 1000, True),
    ("app.exe", 50000, True),
    ("module.pyc", 500, True),
    # Minified files
    ("dist/bundle.min.js", 30000, True),
    ("styles.min.css", 5000, True),
    # Size limits
    ("bigfile.py", 200_000, True),   # > 100KB
    ("empty.py", 0, True),            # empty
    # Normal files — should NOT be skipped
    ("src/main.py", 3000, False),
    ("README.md", 5000, False),
    ("pyproject.toml", 1200, False),
    ("app/models.py", 2500, False),
    (".github/workflows/ci.yml", 800, False),
])
def test_should_skip(path, size, expected):
    assert should_skip(path, size) == expected


def test_is_minified_detects_long_lines():
    # Few lines, one very long line
    content = "a" * 600
    assert is_minified(content) is True


def test_is_minified_normal_code():
    content = "\n".join([f"line {i}" for i in range(20)])
    assert is_minified(content) is False


def test_is_minified_many_lines_long_not_flagged():
    # Many lines with long content is not considered minified
    content = "\n".join(["a" * 600 for _ in range(10)])
    assert is_minified(content) is False
