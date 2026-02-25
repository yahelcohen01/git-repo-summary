from dataclasses import dataclass, field


@dataclass
class RepoIdentifier:
    owner: str
    repo: str


@dataclass
class RepoMetadata:
    owner: str
    repo: str
    description: str | None
    language: str | None
    topics: list[str]
    default_branch: str
    size_kb: int
    stars: int


@dataclass
class TreeEntry:
    path: str
    type: str   # "blob" | "tree"
    size: int | None = None  # bytes, only for blobs
    sha: str | None = None
