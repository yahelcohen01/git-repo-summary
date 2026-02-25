import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.analyzer.context_builder import build_context
from app.analyzer.filter_rules import should_skip
from app.config import settings
from app.github.client import GitHubClient
from app.github.url_parser import parse_github_url
from app.llm.client import LLMClient
from app.models import (
    ConfigurationError,
    ErrorResponse,
    GitHubAPIError,
    InvalidURLError,
    LLMError,
    LLMParseError,
    RateLimitError,
    RepoNotFoundError,
    SummarizeRequest,
    SummarizeResponse,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        _ = settings.effective_api_key
    except ValueError as exc:
        logger.error("Configuration error: %s", exc)
        raise RuntimeError(str(exc)) from exc
    yield


app = FastAPI(title="GitHub Repo Summarizer", version="1.0.0", lifespan=lifespan)


# ── Error handlers ─────────────────────────────────────────────────────────────

def _err(status: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=ErrorResponse(message=message).model_dump(),
    )


@app.exception_handler(InvalidURLError)
async def handle_invalid_url(request: Request, exc: InvalidURLError):
    return _err(400, str(exc))


@app.exception_handler(RepoNotFoundError)
async def handle_not_found(request: Request, exc: RepoNotFoundError):
    return _err(404, str(exc))


@app.exception_handler(RateLimitError)
async def handle_rate_limit(request: Request, exc: RateLimitError):
    return _err(429, str(exc))


@app.exception_handler(GitHubAPIError)
async def handle_github_error(request: Request, exc: GitHubAPIError):
    return _err(502, str(exc))


@app.exception_handler(LLMParseError)
async def handle_llm_parse(request: Request, exc: LLMParseError):
    return _err(502, "Failed to parse LLM response")


@app.exception_handler(LLMError)
async def handle_llm_error(request: Request, exc: LLMError):
    return _err(502, "Failed to generate summary")


@app.exception_handler(ConfigurationError)
async def handle_config_error(request: Request, exc: ConfigurationError):
    return _err(500, "Server configuration error")


@app.exception_handler(asyncio.TimeoutError)
async def handle_timeout(request: Request, exc: asyncio.TimeoutError):
    return _err(504, "Request timed out")


@app.exception_handler(Exception)
async def handle_generic(request: Request, exc: Exception):
    logger.exception("Unhandled error: %s", exc)
    return _err(500, "Internal server error")


# ── Endpoint ───────────────────────────────────────────────────────────────────

@app.post("/summarize", response_model=SummarizeResponse)
async def summarize(request: SummarizeRequest):
    async def _handle():
        # 1. Parse URL
        repo_id = parse_github_url(request.github_url)

        github_client = GitHubClient(token=settings.github_token)
        llm_client = LLMClient(
            api_key=settings.effective_api_key,
            base_url=settings.effective_base_url,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
        )

        try:
            # 2. Fetch repo metadata
            metadata = await github_client.get_repo_metadata(repo_id.owner, repo_id.repo)

            # 3. Fetch file tree
            tree_entries, is_truncated = await github_client.get_tree(
                repo_id.owner, repo_id.repo, metadata.default_branch
            )

            if not tree_entries:
                raise InvalidURLError("Repository appears to be empty")

            # Handle truncated trees (very large repos)
            if is_truncated:
                logger.info("Tree truncated for %s/%s — using selective fetch fallback", repo_id.owner, repo_id.repo)
                tree_entries = await github_client.fetch_selective_tree(
                    repo_id.owner, repo_id.repo, metadata.default_branch
                )

            # 4. Filter
            filtered = [e for e in tree_entries if not should_skip(e.path, e.size)]
            logger.info(
                "%s/%s: %d total entries → %d after filtering",
                repo_id.owner, repo_id.repo, len(tree_entries), len(filtered),
            )

            # 5. Build context
            context = await build_context(
                metadata=metadata,
                tree_entries=filtered,
                github_client=github_client,
                owner=repo_id.owner,
                repo=repo_id.repo,
                branch=metadata.default_branch,
                max_tokens=settings.max_context_tokens,
            )

            # 6. Call LLM
            result = await llm_client.generate_summary(
                owner=repo_id.owner,
                repo=repo_id.repo,
                context=context,
            )

            # 7. Return
            return SummarizeResponse(**result)

        finally:
            await github_client.aclose()
            await llm_client.aclose()

    return await asyncio.wait_for(_handle(), timeout=settings.request_timeout)
