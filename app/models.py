from pydantic import BaseModel, field_validator


class SummarizeRequest(BaseModel):
    github_url: str

    @field_validator("github_url")
    @classmethod
    def validate_url(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("github_url cannot be empty")
        return v.strip()


class SummarizeResponse(BaseModel):
    summary: str
    technologies: list[str]
    structure: str


class ErrorResponse(BaseModel):
    status: str = "error"
    message: str


# ── Custom exceptions ──────────────────────────────────────────────────────────

class SummarizerError(Exception):
    pass


class InvalidURLError(SummarizerError):
    pass


class RepoNotFoundError(SummarizerError):
    pass


class RateLimitError(SummarizerError):
    pass


class GitHubAPIError(SummarizerError):
    pass


class LLMError(SummarizerError):
    pass


class LLMParseError(LLMError):
    pass


class ConfigurationError(SummarizerError):
    pass
