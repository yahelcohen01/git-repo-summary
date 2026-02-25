"""Integration tests for the /summarize endpoint using mocked dependencies."""

import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

from app.config import Settings
from app.main import app

# Use raise_server_exceptions=False so HTTP error responses are returned as-is
client = TestClient(app, raise_server_exceptions=False)


def _mock_metadata():
    from app.github.models import RepoMetadata
    return RepoMetadata(
        owner="psf",
        repo="requests",
        description="A simple HTTP library",
        language="Python",
        topics=["http", "python"],
        default_branch="main",
        size_kb=5000,
        stars=50000,
    )


def _mock_tree():
    from app.github.models import TreeEntry
    return [
        TreeEntry(path="README.md", type="blob", size=3000),
        TreeEntry(path="pyproject.toml", type="blob", size=800),
        TreeEntry(path="src/requests/api.py", type="blob", size=5000),
        TreeEntry(path="src/requests/models.py", type="blob", size=8000),
        TreeEntry(path="tests/test_requests.py", type="blob", size=4000),
    ], False


@patch.object(Settings, "effective_api_key", new_callable=PropertyMock, return_value="test-key")
@patch.object(Settings, "effective_base_url", new_callable=PropertyMock, return_value="https://api.example.com/v1")
@patch("app.main.GitHubClient")
@patch("app.main.LLMClient")
def test_summarize_success(mock_llm_cls, mock_gh_cls, _base_url, _api_key):
    # Set up GitHub client mock
    gh_instance = AsyncMock()
    gh_instance.get_repo_metadata = AsyncMock(return_value=_mock_metadata())
    gh_instance.get_tree = AsyncMock(return_value=_mock_tree())
    gh_instance.get_file_content = AsyncMock(return_value="# Requests\nA simple HTTP library.")
    gh_instance.fetch_files_parallel = AsyncMock(return_value=[])
    gh_instance.aclose = AsyncMock()
    mock_gh_cls.return_value = gh_instance

    # Set up LLM client mock
    llm_instance = AsyncMock()
    llm_instance.generate_summary = AsyncMock(return_value={
        "summary": "Requests is a Python HTTP library.",
        "technologies": ["Python", "urllib3"],
        "structure": "Standard Python package with src/ layout.",
    })
    llm_instance.aclose = AsyncMock()
    mock_llm_cls.return_value = llm_instance

    response = client.post("/summarize", json={"github_url": "https://github.com/psf/requests"})

    assert response.status_code == 200
    data = response.json()
    assert "summary" in data
    assert "technologies" in data
    assert "structure" in data
    assert isinstance(data["technologies"], list)


def test_summarize_invalid_url():
    response = client.post("/summarize", json={"github_url": "https://google.com/foo/bar"})
    assert response.status_code == 400
    assert response.json()["status"] == "error"


def test_summarize_not_github():
    response = client.post("/summarize", json={"github_url": "not-a-url"})
    assert response.status_code == 400


def test_summarize_missing_field():
    response = client.post("/summarize", json={})
    assert response.status_code == 422


@patch.object(Settings, "effective_api_key", new_callable=PropertyMock, return_value="test-key")
@patch.object(Settings, "effective_base_url", new_callable=PropertyMock, return_value="https://api.example.com/v1")
@patch("app.main.GitHubClient")
@patch("app.main.LLMClient")
def test_summarize_repo_not_found(mock_llm_cls, mock_gh_cls, _base_url, _api_key):
    from app.models import RepoNotFoundError

    gh_instance = AsyncMock()
    gh_instance.get_repo_metadata = AsyncMock(side_effect=RepoNotFoundError("not found"))
    gh_instance.aclose = AsyncMock()
    mock_gh_cls.return_value = gh_instance

    llm_instance = AsyncMock()
    llm_instance.aclose = AsyncMock()
    mock_llm_cls.return_value = llm_instance

    response = client.post("/summarize", json={"github_url": "https://github.com/nobody/nonexistent-repo-xyz"})
    assert response.status_code == 404
    assert response.json()["status"] == "error"
