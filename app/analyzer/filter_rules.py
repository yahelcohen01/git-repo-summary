"""Hard exclusion rules — files that are always skipped."""

_SKIP_DIR_PREFIXES = (
    "node_modules/",
    "vendor/",
    ".venv/",
    "venv/",
    "__pycache__/",
    ".tox/",
    "bower_components/",
    "jspm_packages/",
    ".pnp/",
    "dist/",
    "build/",
    "out/",
    ".next/",
    "target/",
    "_build/",
    ".output/",
    ".idea/",
    ".vscode/",
    ".vs/",
    ".cache/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".eslintcache",
    "coverage/",
    ".nyc_output/",
    "htmlcov/",
)

_SKIP_EXACT_NAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Pipfile.lock",
    "poetry.lock",
    "Gemfile.lock",
    "composer.lock",
    "Cargo.lock",
    "go.sum",
    "shrinkwrap.json",
    "packages.lock.json",
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
}

_SKIP_EXTENSIONS = {
    # Images
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".bmp", ".tiff",
    # Fonts
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    # Archives
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".jar", ".war",
    # Binaries / compiled
    ".exe", ".dll", ".so", ".dylib", ".o", ".a",
    ".pyc", ".pyo", ".class", ".wasm",
    # Documents
    ".pdf", ".doc", ".docx", ".xls", ".xlsx",
    # Media
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".flv",
    # Data
    ".sqlite", ".db", ".dat",
    # Source maps
    ".map",
}

_SKIP_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".chunk.js",
    ".pb.go",
    ".g.dart",
    ".freezed.dart",
    ".swp",
    ".swo",
)

_MAX_FILE_SIZE = 100_000  # 100 KB


def should_skip(path: str, size: int | None) -> bool:
    """Return True if the file should be excluded from analysis."""
    # Size-based
    if size is not None:
        if size == 0:
            return True
        if size > _MAX_FILE_SIZE:
            return True

    # Filename-only (no path)
    filename = path.split("/")[-1]

    if filename in _SKIP_EXACT_NAMES:
        return True

    # OS/editor noise
    if filename.endswith(("~",)):
        return True

    # Directory prefixes — check if any segment matches
    lower = path.lower()
    for prefix in _SKIP_DIR_PREFIXES:
        if lower.startswith(prefix) or f"/{prefix}" in lower:
            return True

    # Extension-based
    dot = filename.rfind(".")
    if dot != -1:
        ext = filename[dot:].lower()
        if ext in _SKIP_EXTENSIONS:
            return True

    # Suffix-based (e.g. .min.js, .pb.go)
    lower_filename = filename.lower()
    for suffix in _SKIP_SUFFIXES:
        if lower_filename.endswith(suffix):
            return True

    # Generated file patterns
    if ".generated." in lower_filename:
        return True

    return False


def is_minified(content: str) -> bool:
    """Post-fetch check: treat file as minified if very few lines with very long lines."""
    lines = content.splitlines()
    if len(lines) < 5 and any(len(line) > 500 for line in lines):
        return True
    return False
