"""Assign an importance score (0–100) to each file that passes filtering."""

from app.github.models import TreeEntry

# ── Extension sets ─────────────────────────────────────────────────────────────

_CODE_EXTENSIONS = {
    ".py", ".ts", ".js", ".tsx", ".jsx",
    ".go", ".rs", ".java", ".kt", ".rb",
    ".php", ".cs", ".cpp", ".c", ".h",
    ".swift", ".scala", ".ex", ".exs",
    ".hs", ".ml", ".clj",
}

_SOURCE_DIRS = {"src", "lib", "app", "pkg", "cmd", "internal", "core"}

_TEST_DIRS = {"tests", "test", "spec", "__tests__"}

# ── Helpers ────────────────────────────────────────────────────────────────────

def _filename(path: str) -> str:
    return path.split("/")[-1]


def _ext(path: str) -> str:
    name = _filename(path)
    dot = name.rfind(".")
    return name[dot:].lower() if dot != -1 else ""


def _depth(path: str) -> int:
    return path.count("/")


def _is_test_file(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    if any(d in _TEST_DIRS for d in parts[:-1]):
        return True
    if name.startswith("test_") or name.endswith(("_test.py", "_test.go")):
        return True
    ext = _ext(path)
    stem = name[: name.rfind(".")] if "." in name else name
    if stem.endswith((".spec", ".test")):
        return True
    return False


def _base_score(path: str, repo_language: str | None) -> int:  # noqa: C901
    name = _filename(path)
    lower_name = name.lower()
    parts = path.split("/")
    at_root = len(parts) == 1

    # P0 — README (root preferred but any README counts)
    if lower_name in {"readme.md", "readme.rst", "readme.txt", "readme"}:
        return 100

    # P1 — Package manifests
    _manifests_root = {
        "package.json", "pyproject.toml", "cargo.toml", "go.mod",
        "pom.xml", "build.gradle", "build.gradle.kts", "gemfile",
        "composer.json", "setup.py", "setup.cfg", "cmakelists.txt",
    }
    if lower_name in _manifests_root and (at_root or len(parts) == 2):
        return 90

    # P1 — Containerization
    if lower_name in {"dockerfile", "docker-compose.yml", "docker-compose.yaml"}:
        return 85

    # Monorepo config
    if lower_name in {"lerna.json", "pnpm-workspace.yaml", "turbo.json"}:
        return 85

    # Sub-manifests in monorepo packages
    if lower_name == "package.json" and len(parts) >= 3 and parts[-3] in {"packages", "apps"}:
        return 80

    # P2 — Entry points
    _entry_points = {
        "main.py", "app.py", "server.py", "index.ts", "index.js",
        "main.go", "main.rs", "lib.rs", "app.tsx", "app.jsx", "manage.py",
    }
    if lower_name in _entry_points:
        return 80

    # P2 — CI/CD
    if (
        path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml"))
        or lower_name in {".gitlab-ci.yml", "jenkinsfile", ".circleci/config.yml"}
    ):
        return 75

    # P2 — Build / tooling config
    _build_configs = {
        "makefile", "taskfile.yml", "justfile",
        "tsconfig.json", ".eslintrc", ".eslintrc.js", ".eslintrc.json",
    }
    _build_suffixes = (
        "webpack.config.js", "webpack.config.ts",
        "vite.config.js", "vite.config.ts",
        "tailwind.config.js", "tailwind.config.ts",
        "next.config.js", "next.config.ts",
        "nuxt.config.js", "nuxt.config.ts",
    )
    if lower_name in _build_configs or lower_name in _build_suffixes:
        return 70

    # P3 — Project docs
    if lower_name in {
        "contributing.md", "changelog.md", "architecture.md",
        "api.md",
    }:
        return 65
    if path in {"docs/index.md", "docs/README.md", "docs/readme.md"}:
        return 65

    # P3 — Environment / config examples
    if lower_name in {".env.example", ".env.sample"}:
        return 65
    if lower_name in {"settings.py"} and "config" in path.lower():
        return 65
    if parts[-2] == "config" if len(parts) >= 2 else False:
        ext = _ext(path)
        if ext in {".py", ".ts", ".js", ".yml", ".yaml", ".json"}:
            return 65

    # P5 — Tests (check before generic source so tests score lower)
    if _is_test_file(path):
        return 25

    # P4 — Source files in core dirs
    first_dir = parts[0].lower() if len(parts) > 1 else ""
    if first_dir in _SOURCE_DIRS and _ext(path) in _CODE_EXTENSIONS:
        return 55

    # P4 — Other source files
    if _ext(path) in _CODE_EXTENSIONS:
        return 45

    # P5 — Misc config files
    if _ext(path) in {".toml", ".yaml", ".yml", ".json", ".xml", ".ini", ".cfg"}:
        return 20

    # P6 — Everything else
    return 10


def score_file(path: str, size: int, repo_language: str | None) -> int:
    base = _base_score(path, repo_language)

    # Depth modifier: -3 per level, floored at keeping score >= 5
    depth = _depth(path)
    depth_mod = -3 * depth

    score = base + depth_mod

    # Size modifier (not applied to high-value files like README/manifests)
    if base < 90 and size > 10_000:
        size_penalty = -1 * ((size - 10_000) // 1_000)
        size_penalty = max(size_penalty, -20)
        score += size_penalty

    # Repo language bonus
    if repo_language:
        lang_ext_map = {
            "Python": ".py",
            "TypeScript": ".ts",
            "JavaScript": ".js",
            "Go": ".go",
            "Rust": ".rs",
            "Java": ".java",
            "Kotlin": ".kt",
            "Ruby": ".rb",
            "PHP": ".php",
            "C#": ".cs",
            "C++": ".cpp",
            "C": ".c",
            "Swift": ".swift",
            "Scala": ".scala",
            "Elixir": ".ex",
            "Haskell": ".hs",
        }
        expected_ext = lang_ext_map.get(repo_language)
        if expected_ext and _ext(path) == expected_ext:
            score += 5

    return max(score, 5)


def score_entries(
    entries,
    repo_language: str | None,
    exclude_paths: set[str] | None = None,
) -> list[tuple[int, "TreeEntry"]]:
    """Return [(score, entry)] sorted descending, blobs only, excluding given paths."""
    exclude = exclude_paths or set()
    scored = []
    for entry in entries:
        if entry.type != "blob":
            continue
        if entry.path in exclude:
            continue
        s = score_file(entry.path, entry.size or 0, repo_language)
        scored.append((s, entry))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored
