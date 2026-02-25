import asyncio
import base64
import logging

import httpx

from app.github.models import RepoIdentifier, RepoMetadata, TreeEntry
from app.models import GitHubAPIError, RateLimitError, RepoNotFoundError

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.github.com"
_TIMEOUT = 15.0
_MAX_RETRIES = 2
_FETCH_SEMAPHORE_SIZE = 5


class GitHubClient:
    def __init__(self, token: str | None = None):
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "github-repo-summarizer",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        self._client = httpx.AsyncClient(
            base_url=_BASE_URL,
            headers=headers,
            timeout=_TIMEOUT,
        )
        self._semaphore = asyncio.Semaphore(_FETCH_SEMAPHORE_SIZE)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self._client.aclose()

    async def aclose(self):
        await self._client.aclose()

    # ── Internal helpers ───────────────────────────────────────────────────────

    async def _get(self, path: str, params: dict | None = None) -> dict | list:
        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                response = await self._client.get(path, params=params)
            except httpx.RequestError as exc:
                last_exc = GitHubAPIError(f"Network error contacting GitHub: {exc}")
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(2 ** attempt)
                continue

            if response.status_code == 404:
                raise RepoNotFoundError("Repository not found or is private")

            if response.status_code == 403:
                remaining = response.headers.get("X-RateLimit-Remaining", "1")
                if remaining == "0":
                    raise RateLimitError("GitHub API rate limit exceeded")
                raise RepoNotFoundError("Access denied — repository may be private")

            if response.status_code >= 500:
                last_exc = GitHubAPIError(
                    f"GitHub API returned {response.status_code}"
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(2 ** attempt)
                continue

            response.raise_for_status()
            return response.json()

        raise last_exc or GitHubAPIError("Failed to fetch data from GitHub")

    # ── Public API ─────────────────────────────────────────────────────────────

    async def get_repo_metadata(self, owner: str, repo: str) -> RepoMetadata:
        data = await self._get(f"/repos/{owner}/{repo}")
        return RepoMetadata(
            owner=owner,
            repo=repo,
            description=data.get("description"),
            language=data.get("language"),
            topics=data.get("topics", []),
            default_branch=data.get("default_branch", "main"),
            size_kb=data.get("size", 0),
            stars=data.get("stargazers_count", 0),
        )

    async def get_tree(
        self, owner: str, repo: str, branch: str
    ) -> tuple[list[TreeEntry], bool]:
        data = await self._get(
            f"/repos/{owner}/{repo}/git/trees/{branch}",
            params={"recursive": "1"},
        )
        entries = [
            TreeEntry(
                path=item["path"],
                type=item["type"],
                size=item.get("size"),
                sha=item.get("sha"),
            )
            for item in data.get("tree", [])
        ]
        is_truncated: bool = data.get("truncated", False)
        return entries, is_truncated

    async def get_tree_non_recursive(
        self, owner: str, repo: str, tree_sha: str
    ) -> list[TreeEntry]:
        data = await self._get(f"/repos/{owner}/{repo}/git/trees/{tree_sha}")
        return [
            TreeEntry(
                path=item["path"],
                type=item["type"],
                size=item.get("size"),
                sha=item.get("sha"),
            )
            for item in data.get("tree", [])
        ]

    async def get_file_content(
        self, owner: str, repo: str, path: str, ref: str
    ) -> str | None:
        try:
            data = await self._get(
                f"/repos/{owner}/{repo}/contents/{path}",
                params={"ref": ref},
            )
        except (RepoNotFoundError, GitHubAPIError):
            return None

        if isinstance(data, list):
            # Path is a directory
            return None

        encoding = data.get("encoding", "")
        content_b64 = data.get("content", "")

        if encoding != "base64" or not content_b64:
            return None

        try:
            raw_bytes = base64.b64decode(content_b64)
            return raw_bytes.decode("utf-8")
        except Exception:
            return None

    async def fetch_files_parallel(
        self,
        owner: str,
        repo: str,
        branch: str,
        entries: list[TreeEntry],
    ) -> list[tuple[TreeEntry, str | None]]:
        async def _fetch_one(entry: TreeEntry) -> tuple[TreeEntry, str | None]:
            async with self._semaphore:
                content = await self.get_file_content(owner, repo, entry.path, branch)
                return entry, content

        results = await asyncio.gather(*[_fetch_one(e) for e in entries])
        return list(results)

    async def fetch_selective_tree(
        self,
        owner: str,
        repo: str,
        branch: str,
    ) -> list[TreeEntry]:
        """Fallback for truncated recursive trees: fetch root + expand key dirs."""
        # First get root tree to find the branch's root sha
        root_data = await self._get(
            f"/repos/{owner}/{repo}/git/trees/{branch}"
        )
        root_entries = [
            TreeEntry(
                path=item["path"],
                type=item["type"],
                size=item.get("size"),
                sha=item.get("sha"),
            )
            for item in root_data.get("tree", [])
        ]

        key_dirs = {
            "src", "lib", "app", "pkg", "cmd", "internal",
            "core", "packages", "apps", "source", "sources",
        }

        dirs_to_expand = [
            e for e in root_entries
            if e.type == "tree" and e.path.lower() in key_dirs and e.sha
        ]

        async def _expand(entry: TreeEntry) -> list[TreeEntry]:
            try:
                children = await self.get_tree_non_recursive(owner, repo, entry.sha)
                return [
                    TreeEntry(
                        path=f"{entry.path}/{child.path}",
                        type=child.type,
                        size=child.size,
                        sha=child.sha,
                    )
                    for child in children
                ]
            except Exception:
                return []

        expanded = await asyncio.gather(*[_expand(d) for d in dirs_to_expand])
        all_entries = list(root_entries)
        for batch in expanded:
            all_entries.extend(batch)

        return all_entries
