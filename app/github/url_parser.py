from urllib.parse import urlparse

from app.github.models import RepoIdentifier
from app.models import InvalidURLError

_VALID_HOSTS = {"github.com", "www.github.com"}


def parse_github_url(raw: str) -> RepoIdentifier:
    """Parse a GitHub repository URL and return (owner, repo).

    Accepted formats:
        https://github.com/owner/repo
        https://github.com/owner/repo.git
        https://github.com/owner/repo/tree/some-branch
        http://github.com/owner/repo
        https://www.github.com/owner/repo
    """
    raw = raw.strip()
    if not raw:
        raise InvalidURLError("github_url cannot be empty")

    # Ensure there's a scheme so urlparse works correctly
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw

    try:
        parsed = urlparse(raw)
    except Exception:
        raise InvalidURLError(f"Invalid URL: {raw!r}")

    if parsed.scheme not in ("http", "https"):
        raise InvalidURLError(f"URL must use http or https, got: {parsed.scheme!r}")

    host = (parsed.hostname or "").lower()
    if host not in _VALID_HOSTS:
        raise InvalidURLError(f"URL must point to github.com, got: {host!r}")

    # Split path into segments, dropping empty strings from leading/trailing slashes
    segments = [s for s in parsed.path.split("/") if s]

    if len(segments) < 2:
        raise InvalidURLError(
            "URL must include both owner and repository name "
            "(e.g. https://github.com/owner/repo)"
        )

    owner = segments[0]
    repo = segments[1]

    # Strip trailing .git
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not owner or not repo:
        raise InvalidURLError("Owner and repository name cannot be empty")

    return RepoIdentifier(owner=owner, repo=repo)
