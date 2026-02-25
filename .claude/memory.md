# Project Memory

## Implementation Status
Full implementation complete. All 59 tests pass.

## Nebius API
- Correct base URL: `https://api.studio.nebius.ai/v1` (NOT `.com`)
- Working model: `meta-llama/Llama-3.3-70B-Instruct` (Meta-Llama-3.1-70B-Instruct no longer exists on the platform)
- List models: `GET /v1/models` with `Authorization: Bearer <key>`

## Bugs Found and Fixed
1. **tree_renderer.py** — `_render` was iterating over ALL TreeEntry objects (both `type="blob"` and `type="tree"`). Directory entries from the GitHub API would set `tree["src"] = None`, then file entries like `src/main.py` would try to traverse `None` → `TypeError`. Fix: skip non-blob entries in `_render`; also add null-guard in `_insert` for robustness.

## Key Decisions Made During Implementation

### Pydantic Settings + PropertyMock
`@property` methods on `pydantic_settings.BaseSettings` cannot be patched via `PropertyMock` on a settings *instance* (pydantic's `__delattr__` blocks teardown). The fix: patch on the *class* using `patch.object(Settings, "effective_api_key", new_callable=PropertyMock, return_value="...")`.

### TestClient Configuration
Use `TestClient(app, raise_server_exceptions=False)` in integration tests so that HTTP error responses (404, 400, etc.) are returned as JSON rather than re-raised as exceptions.

### Lifespan vs on_event
FastAPI deprecated `@app.on_event("startup")`. Used `@asynccontextmanager` lifespan pattern instead.

### Test Isolation for API Key Errors
`settings.effective_api_key` raises `ValueError` (not `ConfigurationError`), which falls through to the generic 500 handler. Integration tests must patch this before the endpoint runs.

## Project Structure
See CLAUDE.md for full architecture. All modules implemented as per `.claude/spec.md`.

## Python Environment
- Python 3.12.10 at `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3`
- Use `python3 -m pip` (not `pip`) and `python3 -m pytest` (not `pytest`)
