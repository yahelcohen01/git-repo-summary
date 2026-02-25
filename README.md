# GitHub Repository Summarizer

A FastAPI service that accepts a GitHub repository URL and returns a human-readable summary: what the project does, what technologies it uses, and how it's structured.

## Setup

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env
# Edit .env and set NEBIUS_API_KEY or OPENAI_API_KEY

# 3. Start the server
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `NEBIUS_API_KEY` | Yes* | Nebius Token Factory API key |
| `OPENAI_API_KEY` | Yes* | Alternative: OpenAI API key |
| `GITHUB_TOKEN` | No | GitHub PAT — raises rate limit from 60 to 5,000 req/hr (recommended) |
| `LLM_MODEL` | No | Override default model (default: `meta-llama/Llama-3.3-70B-Instruct`) |
| `LLM_API_BASE_URL` | No | Override LLM API base URL |

*One of `NEBIUS_API_KEY` or `OPENAI_API_KEY` is required.

## Usage

```bash
curl -X POST http://localhost:8000/summarize \
  -H "Content-Type: application/json" \
  -d '{"github_url": "https://github.com/psf/requests"}'
```

**Response:**

```json
{
  "summary": "Requests is a popular Python HTTP library...",
  "technologies": ["Python", "urllib3", "certifi", "charset-normalizer"],
  "structure": "Standard Python package layout with source in src/requests/, tests in tests/, and documentation in docs/."
}
```

**Error response:**

```json
{
  "status": "error",
  "message": "Repository not found or is private"
}
```

## Model Choice

**`meta-llama/Llama-3.3-70B-Instruct`** — A capable open-weights instruction-tuned model available on Nebius. At 70B parameters it produces coherent, specific summaries while staying within the low-latency requirements of a synchronous API endpoint. The instruct tuning makes it reliable at following the strict JSON output schema.

## Repository Analysis Approach

**What's included:**
- Repository metadata (description, language, topics, stars) — always
- Directory tree (depth-limited, with collapsed large directories) — always
- README — always fetched first, up to 50% of remaining token budget
- Primary package manifest (`pyproject.toml`, `package.json`, `Cargo.toml`, etc.) — always
- Source files, config files, CI/CD definitions — filled in priority order up to a 12,000-token budget

**What's skipped:**
- Dependency directories (`node_modules/`, `vendor/`, `.venv/`, etc.)
- Build artifacts and output directories (`dist/`, `build/`, `.next/`, etc.)
- Lock files (`package-lock.json`, `poetry.lock`, `go.sum`, etc.)
- Binary and media files (images, fonts, archives, compiled objects)
- Files larger than 100 KB or empty files
- Minified files (detected post-fetch: very few lines with very long lines)

**Priority scoring:**
Files are ranked 0–100 before fetching. README (100) → package manifests (90) → Dockerfiles (85) → entry points (80) → CI/CD (75) → build configs (70) → source files (45–55) → tests (25). Depth and size penalties are applied so shallow, concise files rank higher than deeply nested or bloated ones.

**Context management:**
The service uses a waterfall budget: Phase 1 (metadata + tree + README + manifest) is always assembled first, then Phase 2 files are added greedily in score order until the 12,000-token budget is exhausted. Token count is estimated as `len(text) // 4` — no external tokenizer needed. Files are fetched in parallel (up to 5 concurrent) via the GitHub REST API; nothing is cloned to disk.

## Running Tests

```bash
pytest
pytest tests/test_url_parser.py -v   # single file
pytest tests/test_api.py::test_summarize_success -v  # single test
```
