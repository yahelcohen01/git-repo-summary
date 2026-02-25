import pytest

from app.github.url_parser import parse_github_url
from app.models import InvalidURLError


def test_basic_https():
    r = parse_github_url("https://github.com/psf/requests")
    assert r.owner == "psf"
    assert r.repo == "requests"


def test_strips_dot_git():
    r = parse_github_url("https://github.com/psf/requests.git")
    assert r.repo == "requests"


def test_tree_branch_url():
    r = parse_github_url("https://github.com/owner/repo/tree/main")
    assert r.owner == "owner"
    assert r.repo == "repo"


def test_www_prefix():
    r = parse_github_url("https://www.github.com/owner/repo")
    assert r.owner == "owner"
    assert r.repo == "repo"


def test_http_scheme():
    r = parse_github_url("http://github.com/owner/repo")
    assert r.owner == "owner"
    assert r.repo == "repo"


def test_trailing_slash():
    r = parse_github_url("https://github.com/owner/repo/")
    assert r.owner == "owner"
    assert r.repo == "repo"


def test_empty_string_raises():
    with pytest.raises(InvalidURLError):
        parse_github_url("")


def test_not_github_raises():
    with pytest.raises(InvalidURLError):
        parse_github_url("https://google.com/owner/repo")


def test_no_repo_path_raises():
    with pytest.raises(InvalidURLError):
        parse_github_url("https://github.com/")


def test_only_owner_raises():
    with pytest.raises(InvalidURLError):
        parse_github_url("https://github.com/owner")


def test_no_scheme_still_works():
    r = parse_github_url("github.com/owner/repo")
    assert r.owner == "owner"
    assert r.repo == "repo"
