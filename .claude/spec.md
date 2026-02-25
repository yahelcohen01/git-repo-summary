# GitHub Repository Summarizer API — Technical Specification

## 1. Project Overview

Build a Python API service that accepts a GitHub repository URL and returns a structured, human-readable summary of the project: what it does, what technologies are used, and how it's structured.

**Core challenge:** Repositories can be massive. The system must intelligently select the most informative files, stay within LLM context limits, and produce accurate structured output — all without cloning the repo to disk.

---

## 2. API Contract

### Endpoint: `POST /summarize`

**Request:**

```json
{
  "github_url": "https://github.com/psf/requests"
}
```

**Success Response (200):**

```json
{
  "summary": "Requests is a popular Python library for making HTTP requests...",
  "technologies": ["Python", "urllib3", "certifi"],
  "structure": "The project follows a standard Python package layout with the main source code in `src/requests/`, tests in `tests/`, and documentation in `docs/`."
}
```

**Error Response (4xx/5xx):**

```json
{
  "status": "error",
  "message": "Description of what went wrong"
}
```

---

## 3. Architecture Overview

### 3.1 Approach: GitHub REST API with Surgical File Fetching

We use the GitHub REST API (not git clone, not tarball download) to:

1. Fetch repo metadata in 1 call (description, language, topics, default branch, size)
2. Fetch the full file tree in 1 call (paths + sizes, no content)
3. Analyze the tree to score and rank files by importance
4. Fetch only the top-N most relevant files within a token budget
5. Assemble context and send to LLM for structured summarization

**Why this approach:**

- **Proactive context control** — we see the full tree before fetching any content, enabling budget-aware decisions
- **No disk I/O** — no temp directories, no cleanup, no shell injection risk
- **No system dependencies** — no `git` binary needed, just `httpx`
- **Async-native** — file fetches can be parallelized with `asyncio.gather`
- **Scalable** — stateless, concurrent requests don't compete for disk

### 3.2 System Diagram

```
Client (curl)
    │
    │  POST /summarize { "github_url": "..." }
    ▼
┌──────────────────────────────────────────────────────────────┐
│                      FastAPI Service                          │
│                                                               │
│  ┌────────────┐   ┌──────────────┐   ┌────────────────────┐  │
│  │ URL Parser  │──►│ GitHub Client │──►│ Analyzer + Context │  │
│  │             │   │              │   │ Builder            │  │
│  └────────────┘   └──────┬───────┘   └────────┬───────────┘  │
│                          │                     │              │
│                          ▼                     ▼              │
│                   GitHub REST API        ┌───────────┐        │
│                   (api.github.com)       │ LLM Client │       │
│                                          └─────┬─────┘        │
│                                                ▼              │
│                                         LLM API (Nebius)      │
└──────────────────────────────────────────────────────────────┘
```

### 3.3 Request Flow

```
1. Parse & validate GitHub URL → extract (owner, repo)
2. Fetch repo metadata        → GET /repos/{owner}/{repo}
                                 Extract: description, language, topics, default_branch, size
3. Fetch file tree             → GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1
                                 Handle truncated trees for very large repos
4. Filter tree                 → Remove binary, lock, generated, dependency files
5. Score remaining files       → Assign importance scores based on category, depth, size
6. Build context (adaptive)    → Fetch files in priority order within token budget:
                                 Phase 1 (always): metadata + README + tree + primary manifest
                                 Phase 2 (budget permitting): config, entry points, source files
7. Call LLM                    → Send assembled context with structured prompt
8. Parse response              → Extract JSON with multi-strategy parsing + retry
9. Return to client            → Validated SummaryResponse
```

---

## 4. Project Structure

```
github-repo-summarizer/
├── app/
│   ├── __init__.py
│   ├── main.py                 # FastAPI app, /summarize endpoint, error handlers
│   ├── config.py               # Settings via pydantic-settings (all env vars)
│   ├── models.py               # Request/Response Pydantic models
│   ├── github/
│   │   ├── __init__.py
│   │   ├── client.py           # Async GitHub API client (httpx)
│   │   ├── url_parser.py       # URL validation, extract owner/repo
│   │   └── models.py           # TreeEntry, RepoMetadata dataclasses
│   ├── analyzer/
│   │   ├── __init__.py
│   │   ├── filter_rules.py     # Hard exclusion rules (paths, extensions)
│   │   ├── file_scorer.py      # Importance scoring logic
│   │   ├── tree_renderer.py    # Tree → human-readable string with smart collapsing
│   │   └── context_builder.py  # Adaptive budget-aware context assembly
│   └── llm/
│       ├── __init__.py
│       ├── client.py           # OpenAI-compatible async LLM client
│       └── prompts.py          # System + user prompt templates
├── tests/
│   ├── __init__.py
│   ├── test_url_parser.py
│   ├── test_filter_rules.py
│   ├── test_file_scorer.py
│   ├── test_context_builder.py
│   └── test_api.py             # Integration tests for /summarize
├── requirements.txt
├── .env.example
└── README.md
```

---

## 5. Component Specifications

### 5.1 URL Parser (`app/github/url_parser.py`)

**Input:** Raw string from user request.

**Output:** `RepoIdentifier(owner: str, repo: str)` or raise `InvalidURLError`.

**Accepted formats:**

- `https://github.com/owner/repo`
- `https://github.com/owner/repo.git`
- `https://github.com/owner/repo/tree/some-branch`
- `http://github.com/owner/repo`
- `https://www.github.com/owner/repo`

**Validation rules:**

- Must be a valid URL (use `urllib.parse`)
- Host must be `github.com` or `www.github.com`
- Must have at least 2 path segments after domain (owner + repo)
- Strip trailing `.git` from repo name
- Strip trailing slashes

**Errors:** Raise `InvalidURLError(message)` for all invalid inputs. The endpoint handler maps this to HTTP 400.

---

### 5.2 GitHub Client (`app/github/client.py`)

**Implementation:** Async client using `httpx.AsyncClient` with connection pooling.

**Configuration:**

- Base URL: `https://api.github.com`
- If `GITHUB_TOKEN` env var is set, include `Authorization: Bearer {token}` header
- Timeout: 15 seconds per request
- Retry: up to 2 retries on 5xx responses with exponential backoff (1s, 2s)
- User-Agent header: `github-repo-summarizer`

**Methods:**

```python
async def get_repo_metadata(owner: str, repo: str) -> RepoMetadata
    # GET /repos/{owner}/{repo}
    # Returns: RepoMetadata(description, language, topics, default_branch, size_kb, stars)
    # Errors: 404 → RepoNotFoundError, 403 → check if rate limit

async def get_tree(owner: str, repo: str, branch: str) -> tuple[list[TreeEntry], bool]
    # GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1
    # Returns: (list of TreeEntry(path, type, size), is_truncated)
    # TreeEntry.type is "blob" (file) or "tree" (directory)
    # TreeEntry.size is in bytes (only for blobs)
    # is_truncated: True if GitHub couldn't return the full tree (>100K entries)

async def get_file_content(owner: str, repo: str, path: str, ref: str) -> str | None
    # GET /repos/{owner}/{repo}/contents/{path}?ref={ref}
    # Returns: decoded text content, or None if binary/decode fails
    # The API returns base64-encoded content — always decode
    # Wrap content decoding in try/except for non-UTF8 files → return None

async def get_tree_non_recursive(owner: str, repo: str, tree_sha: str) -> list[TreeEntry]
    # GET /repos/{owner}/{repo}/git/trees/{tree_sha} (no recursive param)
    # Used as fallback when recursive tree is truncated
    # Allows selective expansion of specific directories
```

**Error handling:**

- 404 → raise `RepoNotFoundError("Repository not found or is private")`
- 403 with `X-RateLimit-Remaining: 0` → raise `RateLimitError("GitHub API rate limit exceeded")`
- 403 otherwise → raise `RepoNotFoundError` (likely private repo)
- 5xx after retries → raise `GitHubAPIError("Failed to fetch repository data from GitHub")`
- Graceful degradation: if file fetch fails mid-request, continue with files fetched so far

**Concurrency:** When fetching multiple files, use `asyncio.gather` with a semaphore (max 5 concurrent requests) to parallelize while respecting rate limits.

---

### 5.3 Filter Rules (`app/analyzer/filter_rules.py`)

**Purpose:** Hard exclusion rules — files that are ALWAYS skipped because they add noise, not signal.

**Implement as a function:** `should_skip(path: str, size: int | None) -> bool`

**Skip rules by category:**

**Dependency directories:**

```
node_modules/, vendor/, .venv/, venv/, __pycache__/, .tox/,
bower_components/, jspm_packages/, .pnp/
```

**Build artifacts & output:**

```
dist/, build/, out/, .next/, target/, _build/, .output/,
*.min.js, *.min.css, *.bundle.js, *.chunk.js
```

**Lock files:**

```
package-lock.json, yarn.lock, pnpm-lock.yaml, Pipfile.lock,
poetry.lock, Gemfile.lock, composer.lock, Cargo.lock, go.sum,
shrinkwrap.json, packages.lock.json
```

**Binary & media files (by extension):**

```
Images: .png, .jpg, .jpeg, .gif, .ico, .svg, .webp, .bmp, .tiff
Fonts: .woff, .woff2, .ttf, .eot, .otf
Archives: .zip, .tar, .gz, .bz2, .7z, .rar, .jar, .war
Binaries: .exe, .dll, .so, .dylib, .o, .a, .pyc, .pyo, .class, .wasm
Documents: .pdf, .doc, .docx, .xls, .xlsx
Media: .mp3, .mp4, .wav, .avi, .mov, .flv
Data: .sqlite, .db, .dat
```

**IDE & OS files:**

```
.idea/, .vscode/, .vs/, .DS_Store, Thumbs.db, desktop.ini,
*.swp, *.swo, *~
```

**Cache & generated:**

```
.cache/, .pytest_cache/, .mypy_cache/, .ruff_cache/, .eslintcache,
coverage/, .nyc_output/, htmlcov/, .tox/,
*.pb.go, *.generated.*, *.g.dart, *.freezed.dart,
*.map (source maps)
```

**Size-based exclusions:**

```
Any file > 100KB → skip (too large to be useful for summarization)
Any file with size == 0 → skip (empty, don't waste an API call)
```

**Minified file detection (post-fetch fallback):**
After fetching a file, if it has < 5 lines and any line > 500 characters, treat it as minified → discard.

**Implementation note:** Check path patterns using simple string operations (`path.startswith()`, `path.endswith()`). No need for regex — these are fixed patterns. Use a set for extension lookups.

---

### 5.4 File Scorer (`app/analyzer/file_scorer.py`)

**Purpose:** Assign an importance score (0–100) to each file that passes filtering. This determines fetch priority.

**Function:** `score_file(path: str, size: int, repo_language: str | None) -> int`

**Scoring formula:**

```
score = base_score(path) + depth_modifier(path) + size_modifier(size)
```

**Base scores by category:**

| Priority | Category                 | Pattern matching                                                                                                                                                                             | Base Score |
| -------- | ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| P0       | README                   | `README.md`, `README.rst`, `README.txt`, `README` (case-insensitive, root only)                                                                                                              | 100        |
| P1       | Package manifests        | `package.json` (root), `pyproject.toml`, `Cargo.toml`, `go.mod`, `pom.xml`, `build.gradle`, `build.gradle.kts`, `Gemfile`, `composer.json`, `setup.py`, `setup.cfg`, `CMakeLists.txt` (root) | 90         |
| P1       | Containerization         | `Dockerfile`, `docker-compose.yml`, `docker-compose.yaml`                                                                                                                                    | 85         |
| P2       | Entry points             | `main.py`, `app.py`, `server.py`, `index.ts`, `index.js`, `main.go`, `main.rs`, `lib.rs`, `App.tsx`, `App.jsx`, `manage.py`                                                                  | 80         |
| P2       | CI/CD config             | `.github/workflows/*.yml`, `.gitlab-ci.yml`, `Jenkinsfile`, `.circleci/config.yml`                                                                                                           | 75         |
| P2       | Build/tooling config     | `Makefile`, `Taskfile.yml`, `justfile`, `webpack.config.*`, `vite.config.*`, `tsconfig.json`, `tailwind.config.*`, `.eslintrc.*`, `next.config.*`, `nuxt.config.*`                           | 70         |
| P3       | Project docs             | `CONTRIBUTING.md`, `CHANGELOG.md`, `ARCHITECTURE.md`, `docs/index.md`, `docs/README.md`, `API.md`                                                                                            | 65         |
| P3       | Environment config       | `.env.example`, `.env.sample`, `config/*.py`, `config/*.ts`, `settings.py`                                                                                                                   | 65         |
| P4       | Source files (core dirs) | Files in `src/`, `lib/`, `app/`, `pkg/`, `cmd/`, `internal/`, `core/` with code extensions                                                                                                   | 55         |
| P4       | Source files (other)     | `*.py`, `*.ts`, `*.js`, `*.tsx`, `*.jsx`, `*.go`, `*.rs`, `*.java`, `*.kt`, `*.rb`, `*.php`, `*.cs`, `*.cpp`, `*.c`, `*.h`, `*.swift`, `*.scala`, `*.ex`, `*.exs`, `*.hs`, `*.ml`, `*.clj`   | 45         |
| P5       | Test files               | Files matching `test_*`, `*_test.*`, `*.spec.*`, `*.test.*`, or in `tests/`, `test/`, `spec/`, `__tests__/`                                                                                  | 25         |
| P5       | Misc config              | `*.toml`, `*.yaml`, `*.yml`, `*.json`, `*.xml`, `*.ini`, `*.cfg` (not already matched above)                                                                                                 | 20         |
| P6       | Everything else          | Any text file not matched above                                                                                                                                                              | 10         |

**Depth modifier:**

```python
depth = path.count('/')
modifier = -3 * depth  # Root files are most important
# Cap: modifier cannot reduce score below 5
```

**Size modifier (applied to files with a base score < 90, i.e. not README/manifests):**

```python
if size > 10_000:  # > 10KB
    modifier = -1 * ((size - 10_000) // 1_000)  # -1 per KB over 10KB
    modifier = max(modifier, -20)  # cap the penalty
```

**Repo language bonus:** If a file's extension matches the repo's primary `language` from GitHub metadata, add `+5` to its score.

**Monorepo awareness:**

- If root contains `lerna.json`, `pnpm-workspace.yaml`, or `turbo.json` → score those files at 85
- Score `packages/*/package.json` and `apps/*/package.json` at 80 (treat as sub-manifests)

---

### 5.5 Tree Renderer (`app/analyzer/tree_renderer.py`)

**Purpose:** Convert the filtered flat tree entry list into a human-readable directory tree string that fits within a token budget.

**Function:** `render_tree(entries: list[TreeEntry], max_tokens: int = 2000) -> str`

**Rendering rules:**

1. **Only include filtered entries** (entries that passed `should_skip` check).
2. **Depth limit:** Show files up to depth 3. At depth 4+, show only directory names, not files.
3. **Directory collapsing:**
   - ≤10 items in a directory: show all
   - 11–30 items: show first 8 + `"... and {N} more files"`
   - \>30 items: show first 5 + `"... and {N} more files (mostly {dominant_extension})"`
4. **Token cap:** If rendered tree exceeds `max_tokens` (estimated as `len(text) // 4`):
   - First attempt: reduce depth limit to 2
   - Second attempt: reduce to depth 1 with directory summary only
5. **Use tree-drawing characters:** `├──`, `└──`, `│   ` for visual hierarchy.

**Example output:**

```
├── src/
│   ├── main.py
│   ├── config.py
│   ├── models/
│   │   ├── user.py
│   │   ├── order.py
│   │   └── ... and 8 more files
│   └── routes/
│       ├── auth.py
│       └── api.py
├── tests/
│   └── ... and 24 more files (mostly .py)
├── README.md
├── pyproject.toml
├── Dockerfile
└── docker-compose.yml
```

---

### 5.6 Context Builder (`app/analyzer/context_builder.py`)

**Purpose:** Assemble the final text context sent to the LLM. This is the most critical component — it directly determines the quality of the summary.

**Function:**

```python
async def build_context(
    metadata: RepoMetadata,
    tree_entries: list[TreeEntry],
    github_client: GitHubClient,
    owner: str,
    repo: str,
    branch: str,
    max_tokens: int = 12000
) -> str
```

**Key design principle:** Adaptive waterfall allocation — no fixed budgets per category. Phase 1 items always get included; remaining budget flows to Phase 2 items by score order.

**Algorithm:**

```
remaining_budget = max_tokens

# ── Phase 1: Always included (high signal, must-have) ──

# 1a. Repo metadata block (~50 tokens, negligible cost)
context += format_metadata(metadata)  # description, language, topics, stars
remaining_budget -= token_estimate(metadata_block)

# 1b. Directory tree (adaptive size)
tree_text = render_tree(filtered_entries, max_tokens=min(2000, remaining_budget * 0.2))
context += f"\n## Directory Structure\n{tree_text}\n"
remaining_budget -= token_estimate(tree_text)

# 1c. README (highest individual value)
readme_entry = find_readme(tree_entries)  # case-insensitive search for README*
if readme_entry:
    readme_content = await github_client.get_file_content(owner, repo, readme_entry.path, branch)
    if readme_content:
        readme_budget = min(remaining_budget * 0.5, 4000)  # up to 50% of remaining, max 4000 tokens
        readme_text = truncate_to_tokens(readme_content, readme_budget)
        context += f"\n## {readme_entry.path}\n{readme_text}\n"
        remaining_budget -= token_estimate(readme_text)
else:
    context += "\n## Note: This repository has no README file.\n"

# 1d. Primary package manifest
manifest = find_primary_manifest(tree_entries)
if manifest:
    manifest_content = await github_client.get_file_content(owner, repo, manifest.path, branch)
    if manifest_content:
        manifest_text = truncate_to_tokens(manifest_content, min(remaining_budget * 0.3, 1500))
        context += f"\n## {manifest.path}\n{manifest_text}\n"
        remaining_budget -= token_estimate(manifest_text)

# ── Phase 2: Fill remaining budget by file score ──

# Get all remaining files, sorted by score descending
# Exclude README and primary manifest (already fetched)
scored_files = score_and_sort(filtered_entries, exclude=[readme_entry, manifest], repo_language=metadata.language)

# Fetch files in parallel batches, respecting budget
files_to_fetch = []
estimated_budget_used = 0
for entry in scored_files:
    estimated_tokens = entry.size // 4  # rough estimate from tree size
    if estimated_tokens > remaining_budget - estimated_budget_used:
        if estimated_tokens > (remaining_budget - estimated_budget_used) * 2:
            continue  # file way too big, skip entirely
        # else: we'll truncate when we fetch it
    files_to_fetch.append(entry)
    estimated_budget_used += min(estimated_tokens, remaining_budget - estimated_budget_used)
    if estimated_budget_used >= remaining_budget:
        break
    if len(files_to_fetch) >= 15:  # hard cap on number of files to fetch
        break

# Fetch in parallel with semaphore
file_contents = await fetch_files_parallel(github_client, owner, repo, branch, files_to_fetch)

# Add to context in score order
for entry, content in file_contents:
    if content is None:
        continue  # fetch failed or binary
    # Post-fetch minified detection
    if is_minified(content):
        continue
    truncated = truncate_to_tokens(content, remaining_budget)
    context += f"\n## {entry.path}\n{truncated}\n"
    remaining_budget -= token_estimate(truncated)
    if remaining_budget <= 0:
        break

return context
```

**Token estimation:**

```python
def token_estimate(text: str) -> int:
    return len(text) // 4  # conservative approximation, no external deps needed
```

**Truncation:**

```python
def truncate_to_tokens(text: str, max_tokens: int) -> str:
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n[... truncated]"
```

**`find_primary_manifest` priority order:**

```
pyproject.toml > package.json > Cargo.toml > go.mod > pom.xml >
build.gradle > Gemfile > composer.json > setup.py > CMakeLists.txt
```

(Check root level first, then one level deep)

**No-README fallback chain:**
If no README is found, look for (in order):

1. `DESCRIPTION` file
2. `docs/index.md` or `docs/README.md`
3. Root-level `.md` files that aren't CHANGELOG/CONTRIBUTING
4. If nothing found: the context just won't have this section; the LLM prompt handles this

**Graceful degradation:**
If file fetches fail mid-request (rate limit, timeout), build context with whatever was successfully fetched. Append a note: `"\n## Note: Some files could not be fetched.\n"`

---

### 5.7 LLM Client (`app/llm/client.py`)

**Implementation:** Async client using `httpx.AsyncClient`, targeting OpenAI-compatible API format.

**Configuration (from Settings):**

```
LLM_API_BASE_URL = "https://api.studio.nebius.com/v1"  (default, overridable)
LLM_MODEL = "meta-llama/Meta-Llama-3.1-70B-Instruct"   (default, overridable)
LLM_TEMPERATURE = 0.2
LLM_MAX_TOKENS = 2000
```

**API key resolution order:**

1. `NEBIUS_API_KEY` env var
2. `OPENAI_API_KEY` env var
3. If neither set → raise `ConfigurationError("No LLM API key configured")`

If `OPENAI_API_KEY` is used and `LLM_API_BASE_URL` is not explicitly set, auto-switch base URL to `https://api.openai.com/v1`.

**Method:**

```python
async def generate_summary(context: str, system_prompt: str) -> dict:
    # POST to {base_url}/chat/completions
    # Body: model, messages (system + user), temperature, max_tokens
    # Parse response: extract content from choices[0].message.content
    # Returns: parsed dict with summary, technologies, structure
```

**Timeout:** 45 seconds for LLM call (they can be slow).

**Response parsing — multi-strategy (critical for reliability):**

````python
def parse_llm_response(raw: str) -> dict:
    # Strategy 1: Direct JSON parse
    try:
        return json.loads(raw)
    except JSONDecodeError:
        pass

    # Strategy 2: Strip markdown code fences
    cleaned = re.sub(r'^```(?:json)?\s*\n?', '', raw.strip())
    cleaned = re.sub(r'\n?```\s*$', '', cleaned)
    try:
        return json.loads(cleaned)
    except JSONDecodeError:
        pass

    # Strategy 3: Extract first JSON object with regex
    match = re.search(r'\{.*\}', raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except JSONDecodeError:
            pass

    raise LLMParseError("Failed to parse LLM response as JSON")
````

**Retry logic:** If parsing fails on first attempt, retry the LLM call once with an appended user message:

```
"Your previous response was not valid JSON. Please respond with ONLY a raw JSON object. No markdown, no backticks, no explanation — just the JSON."
```

**Response validation:** After parsing, validate with Pydantic model. Handle field name mismatches:

- `description` → `summary` (common LLM mistake)
- `tech` / `stack` / `tech_stack` → `technologies`
- `project_structure` / `organization` → `structure`
  If `technologies` is a string instead of list, split on commas.

---

### 5.8 Prompts (`app/llm/prompts.py`)

**System prompt:**

```
You are a senior software engineer analyzing a GitHub repository. You will be given repository metadata, its directory structure, and the contents of key files.

Your task is to produce a structured analysis of the repository.

You MUST respond with a valid JSON object matching this EXACT schema:
{
  "summary": "string — 2-4 sentences describing what this project does, its purpose, and its key features. Be specific and informative, not generic.",
  "technologies": ["string array — list of programming languages, frameworks, libraries, and tools used. Order by importance. Include the primary language, key dependencies, build tools, and infrastructure (e.g., Docker). Omit dev-only tools unless they define the project."],
  "structure": "string — 1-2 sentences describing how the project is organized. Mention the architectural pattern (e.g., monorepo, standard package, microservices) and key directories."
}

Rules:
- For "summary": Focus on WHAT the project does and WHO it's for. If the README explains this well, use that information. If there's no README, infer from code and config.
- For "technologies": Be specific — say "FastAPI" not just "Python web framework". Include infrastructure tools like Docker or Kubernetes if present.
- For "structure": Reference actual directory names from the tree you were given.
- Respond with ONLY the JSON object. No markdown code fences, no preamble, no explanation.
```

**User prompt template:**

```
Analyze the following GitHub repository:

## Repository: {owner}/{repo}

## Metadata
- Description: {description or "No description provided"}
- Primary Language: {language or "Not detected"}
- Topics: {comma-separated topics or "None"}

{context_body}

Respond with the JSON analysis.
```

Where `{context_body}` is the output from the context builder (tree + file contents).

---

### 5.9 Models (`app/models.py`)

```python
from pydantic import BaseModel, HttpUrl, field_validator

class SummarizeRequest(BaseModel):
    github_url: str

    @field_validator("github_url")
    @classmethod
    def validate_url(cls, v: str) -> str:
        # Basic URL format validation
        # Detailed GitHub validation happens in url_parser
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
```

---

### 5.10 Configuration (`app/config.py`)

```python
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # LLM Configuration
    nebius_api_key: str | None = None
    openai_api_key: str | None = None
    llm_api_base_url: str | None = None  # Auto-resolved based on which key is present
    llm_model: str = "meta-llama/Meta-Llama-3.1-70B-Instruct"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 2000

    # GitHub Configuration
    github_token: str | None = None

    # Context Budget
    max_context_tokens: int = 12000
    max_file_size_bytes: int = 100_000  # 100KB - skip files larger than this
    max_files_to_fetch: int = 15

    # Server
    request_timeout: int = 60

    @property
    def effective_api_key(self) -> str:
        if self.nebius_api_key:
            return self.nebius_api_key
        if self.openai_api_key:
            return self.openai_api_key
        raise ValueError("No LLM API key configured. Set NEBIUS_API_KEY or OPENAI_API_KEY.")

    @property
    def effective_base_url(self) -> str:
        if self.llm_api_base_url:
            return self.llm_api_base_url
        if self.nebius_api_key:
            return "https://api.studio.nebius.com/v1"
        if self.openai_api_key:
            return "https://api.openai.com/v1"
        return "https://api.studio.nebius.com/v1"

    class Config:
        env_file = ".env"
        extra = "ignore"
```

---

### 5.11 Main App (`app/main.py`)

```python
# FastAPI app with:
# - POST /summarize endpoint
# - Request validation via Pydantic model
# - Exception handlers mapping custom errors to HTTP status codes
# - Startup event: validate that API key is configured
# - CORS middleware (optional, for flexibility)
```

**Error mapping:**

| Exception               | HTTP Status | Message                        |
| ----------------------- | ----------- | ------------------------------ |
| `InvalidURLError`       | 400         | from exception                 |
| `RepoNotFoundError`     | 404         | from exception                 |
| `RateLimitError`        | 429         | from exception                 |
| `GitHubAPIError`        | 502         | from exception                 |
| `LLMError`              | 502         | "Failed to generate summary"   |
| `LLMParseError`         | 502         | "Failed to parse LLM response" |
| `ConfigurationError`    | 500         | "Server configuration error"   |
| `asyncio.TimeoutError`  | 504         | "Request timed out"            |
| `Exception` (catch-all) | 500         | "Internal server error"        |

All error responses use the `ErrorResponse` model: `{"status": "error", "message": "..."}`.

**Endpoint implementation outline:**

```python
@app.post("/summarize", response_model=SummarizeResponse)
async def summarize(request: SummarizeRequest):
    # 1. Parse URL
    repo_id = parse_github_url(request.github_url)

    # 2. Fetch metadata
    metadata = await github_client.get_repo_metadata(repo_id.owner, repo_id.repo)

    # 3. Fetch tree
    tree_entries, is_truncated = await github_client.get_tree(
        repo_id.owner, repo_id.repo, metadata.default_branch
    )
    if not tree_entries:
        raise InvalidURLError("Repository appears to be empty")

    # Handle truncated tree (very large repos)
    if is_truncated:
        tree_entries = await fetch_selective_tree(github_client, repo_id, metadata.default_branch)

    # 4. Filter
    filtered_entries = [e for e in tree_entries if not should_skip(e.path, e.size)]

    # 5. Build context (includes scoring, fetching, assembly)
    context = await build_context(
        metadata, filtered_entries, github_client,
        repo_id.owner, repo_id.repo, metadata.default_branch,
        settings.max_context_tokens
    )

    # 6. Call LLM
    result = await llm_client.generate_summary(context, SYSTEM_PROMPT)

    # 7. Return validated response
    return SummarizeResponse(**result)
```

---

## 6. Handling Large Repos (Truncated Tree)

When GitHub returns `truncated: true` on the recursive tree (repos with >100K files):

**Fallback strategy:**

```
1. Fetch root tree non-recursively → get top-level entries
2. Identify key directories to expand: src/, lib/, app/, pkg/, cmd/, internal/, core/, packages/, apps/
3. For each key directory, fetch its tree non-recursively (one level)
4. Combine all entries into a single list
5. Proceed with normal filtering/scoring on this partial but representative tree
```

This gives us a workable tree for even massive repos like `kubernetes/kubernetes`, while keeping API calls bounded (~10 max for tree expansion).

---

## 7. Error Handling Design

**Custom exception hierarchy:**

```
SummarizerError (base)
├── InvalidURLError            → 400
├── RepoNotFoundError          → 404
├── RateLimitError             → 429
├── GitHubAPIError             → 502
├── LLMError                   → 502
│   └── LLMParseError          → 502
└── ConfigurationError         → 500
```

**Timeout:** Wrap the entire request handler in `asyncio.wait_for(handler(), timeout=settings.request_timeout)`.

---

## 8. Dependencies (`requirements.txt`)

```
fastapi>=0.104.0
uvicorn[standard]>=0.24.0
httpx>=0.25.0
pydantic>=2.5.0
pydantic-settings>=2.1.0
python-dotenv>=1.0.0
```

No heavy dependencies needed. No tiktoken, no git, no GitHub SDK — just HTTP calls.

---

## 9. README.md Requirements

The README must include:

1. **Project title and one-line description**
2. **Setup instructions:**
   ```
   git clone / cd / pip install -r requirements.txt
   cp .env.example .env  # edit with your API key
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
3. **Environment variables table:**
   | Variable | Required | Description |
   |----------|----------|-------------|
   | `NEBIUS_API_KEY` | Yes* | Nebius Token Factory API key |
   | `OPENAI_API_KEY` | Yes* | Alternative: OpenAI API key |
   | `GITHUB_TOKEN` | No | GitHub PAT for higher rate limits |
   | `LLM_MODEL` | No | Override default model |
   \*One of these is required.
4. **Example curl command**
5. **Model choice and rationale** (1-2 sentences)
6. **Approach to repository analysis** — explain the adaptive file scoring and context budget system

---

## 10. Testing Guidance

**Repos to test against (varying complexity):**

| Repo                     | Challenge                              |
| ------------------------ | -------------------------------------- |
| `psf/requests`           | Standard Python package, good README   |
| `expressjs/express`      | JavaScript/Node.js ecosystem           |
| `denoland/deno`          | Large Rust project                     |
| `vercel/next.js`         | Monorepo with packages/                |
| `kelseyhightower/nocode` | Nearly empty repo (edge case)          |
| A private repo URL       | Should return 404 error                |
| `https://google.com`     | Should return 400 error                |
| `https://github.com/`    | Should return 400 error (no repo path) |

---

## 11. Implementation Priority Order

Build in this order to have a working MVP at every step:

1. **Config + Models** — settings, request/response models, custom exceptions
2. **URL Parser** — validation and extraction
3. **GitHub Client** — metadata, tree, file content fetching
4. **Filter Rules** — hard exclusion logic
5. **File Scorer** — importance ranking
6. **Tree Renderer** — human-readable tree string
7. **Context Builder** — the adaptive assembly engine
8. **LLM Client + Prompts** — API call and response parsing
9. **Main App** — wire everything together, error handlers
10. **README** — setup instructions and design explanation
11. **Tests** — unit tests for parser, filter, scorer; integration test for endpoint
