"""Adaptive, budget-aware context assembly for LLM summarization."""

import logging

from app.analyzer.file_scorer import score_entries
from app.analyzer.filter_rules import is_minified
from app.analyzer.tree_renderer import render_tree
from app.github.client import GitHubClient
from app.github.models import RepoMetadata, TreeEntry

logger = logging.getLogger(__name__)

_MANIFEST_PRIORITY = [
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "Gemfile",
    "composer.json",
    "setup.py",
    "setup.cfg",
    "CMakeLists.txt",
]


def _token_estimate(text: str) -> int:
    return len(text) // 4


def _truncate(text: str, max_tokens: int) -> str:
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n[... truncated]"


def _format_metadata(metadata: RepoMetadata) -> str:
    lines = [f"Repository: {metadata.owner}/{metadata.repo}"]
    if metadata.description:
        lines.append(f"Description: {metadata.description}")
    if metadata.language:
        lines.append(f"Primary Language: {metadata.language}")
    if metadata.topics:
        lines.append(f"Topics: {', '.join(metadata.topics)}")
    lines.append(f"Stars: {metadata.stars:,}")
    lines.append(f"Size: {metadata.size_kb:,} KB")
    return "\n".join(lines)


def _find_readme(entries: list[TreeEntry]) -> TreeEntry | None:
    readme_names = {"readme.md", "readme.rst", "readme.txt", "readme"}
    # Prefer root-level READMEs first
    for entry in entries:
        if entry.type != "blob":
            continue
        filename = entry.path.split("/")[-1].lower()
        if filename in readme_names and "/" not in entry.path:
            return entry
    # Fallback: any README anywhere
    for entry in entries:
        if entry.type != "blob":
            continue
        filename = entry.path.split("/")[-1].lower()
        if filename in readme_names:
            return entry
    # Further fallback: docs/index.md, docs/README.md, root .md files
    for entry in entries:
        if entry.type != "blob":
            continue
        if entry.path.lower() in {"docs/index.md", "docs/readme.md"}:
            return entry
    for entry in entries:
        if entry.type != "blob":
            continue
        parts = entry.path.split("/")
        name = parts[-1].lower()
        if len(parts) == 1 and name.endswith(".md") and name not in {"changelog.md", "contributing.md"}:
            return entry
    return None


def _find_primary_manifest(entries: list[TreeEntry]) -> TreeEntry | None:
    # Index by lowercase path for fast lookup
    by_path = {e.path.lower(): e for e in entries if e.type == "blob"}

    for manifest_name in _MANIFEST_PRIORITY:
        lower = manifest_name.lower()
        # Check root level
        if lower in by_path:
            return by_path[lower]
        # Check one level deep
        for path_lower, entry in by_path.items():
            parts = path_lower.split("/")
            if len(parts) == 2 and parts[-1] == lower:
                return entry
    return None


async def build_context(
    metadata: RepoMetadata,
    tree_entries: list[TreeEntry],
    github_client: GitHubClient,
    owner: str,
    repo: str,
    branch: str,
    max_tokens: int = 12000,
) -> str:
    remaining = max_tokens
    parts: list[str] = []
    fetched_paths: set[str] = set()
    had_fetch_errors = False

    # ── Phase 1a: Repo metadata (cheap, always include) ───────────────────────
    meta_block = _format_metadata(metadata)
    parts.append(f"## Repository Metadata\n{meta_block}")
    remaining -= _token_estimate(meta_block)

    # ── Phase 1b: Directory tree ──────────────────────────────────────────────
    tree_budget = min(2000, int(remaining * 0.2))
    tree_text = render_tree(tree_entries, max_tokens=tree_budget)
    parts.append(f"## Directory Structure\n{tree_text}")
    remaining -= _token_estimate(tree_text)

    # ── Phase 1c: README ──────────────────────────────────────────────────────
    readme_entry = _find_readme(tree_entries)
    if readme_entry:
        try:
            readme_content = await github_client.get_file_content(
                owner, repo, readme_entry.path, branch
            )
            if readme_content:
                readme_budget = min(int(remaining * 0.5), 4000)
                readme_text = _truncate(readme_content, readme_budget)
                parts.append(f"## {readme_entry.path}\n{readme_text}")
                remaining -= _token_estimate(readme_text)
                fetched_paths.add(readme_entry.path)
        except Exception:
            had_fetch_errors = True
            logger.warning("Failed to fetch README")
    else:
        parts.append("## Note: This repository has no README file.")

    # ── Phase 1d: Primary manifest ────────────────────────────────────────────
    manifest_entry = _find_primary_manifest(tree_entries)
    if manifest_entry and manifest_entry.path not in fetched_paths:
        try:
            manifest_content = await github_client.get_file_content(
                owner, repo, manifest_entry.path, branch
            )
            if manifest_content:
                manifest_budget = min(int(remaining * 0.3), 1500)
                manifest_text = _truncate(manifest_content, manifest_budget)
                parts.append(f"## {manifest_entry.path}\n{manifest_text}")
                remaining -= _token_estimate(manifest_text)
                fetched_paths.add(manifest_entry.path)
        except Exception:
            had_fetch_errors = True
            logger.warning("Failed to fetch primary manifest")

    # ── Phase 2: Fill remaining budget by score ───────────────────────────────
    if remaining > 200:
        scored = score_entries(tree_entries, metadata.language, exclude_paths=fetched_paths)

        entries_to_fetch: list[TreeEntry] = []
        estimated_used = 0

        for score, entry in scored:
            if len(entries_to_fetch) >= 15:
                break
            estimated_tokens = (entry.size or 0) // 4
            available = remaining - estimated_used
            if estimated_tokens > available * 2:
                # Way too big even with truncation, skip
                continue
            entries_to_fetch.append(entry)
            estimated_used += min(estimated_tokens, available)
            if estimated_used >= remaining:
                break

        if entries_to_fetch:
            try:
                fetched = await github_client.fetch_files_parallel(
                    owner, repo, branch, entries_to_fetch
                )
            except Exception:
                had_fetch_errors = True
                fetched = []

            for entry, content in fetched:
                if remaining <= 0:
                    break
                if content is None:
                    continue
                if is_minified(content):
                    continue
                truncated = _truncate(content, remaining)
                parts.append(f"## {entry.path}\n{truncated}")
                remaining -= _token_estimate(truncated)

    if had_fetch_errors:
        parts.append("## Note: Some files could not be fetched.")

    return "\n\n".join(parts)
