"""Async LLM client targeting an OpenAI-compatible chat completions API."""

import json
import logging
import re

import httpx

from app.llm.prompts import RETRY_MESSAGE, SYSTEM_PROMPT, build_user_prompt
from app.models import LLMError, LLMParseError

logger = logging.getLogger(__name__)

_LLM_TIMEOUT = 45.0


class LLMClient:
    def __init__(self, api_key: str, base_url: str, model: str, temperature: float, max_tokens: int):
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=_LLM_TIMEOUT,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self._client.aclose()

    async def aclose(self):
        await self._client.aclose()

    async def generate_summary(
        self, owner: str, repo: str, context: str
    ) -> dict:
        user_prompt = build_user_prompt(owner, repo, context)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        raw = await self._call(messages)

        try:
            return _parse_and_validate(raw)
        except LLMParseError:
            logger.warning("First parse attempt failed — retrying LLM with explicit JSON instruction")
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content": RETRY_MESSAGE})
            raw2 = await self._call(messages)
            return _parse_and_validate(raw2)

    async def _call(self, messages: list[dict]) -> str:
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
        }
        try:
            response = await self._client.post("/chat/completions", json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise LLMError(f"LLM API returned {exc.response.status_code}: {exc.response.text[:200]}")
        except httpx.RequestError as exc:
            raise LLMError(f"Network error contacting LLM API: {exc}")

        data = response.json()
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"Unexpected LLM response structure: {exc}") from exc


# ── Response parsing ───────────────────────────────────────────────────────────

def _parse_and_validate(raw: str) -> dict:
    parsed = _parse_json(raw)
    return _normalize(parsed)


def _parse_json(raw: str) -> dict:
    # Strategy 1: direct
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Strategy 2: strip markdown code fences
    cleaned = re.sub(r"^```(?:json)?\s*\n?", "", raw.strip())
    cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Strategy 3: extract first {...} block
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    raise LLMParseError("Failed to parse LLM response as JSON")


def _normalize(data: dict) -> dict:
    """Handle common field name mismatches from the LLM."""
    # summary field aliases
    if "summary" not in data:
        for alias in ("description", "overview", "about"):
            if alias in data:
                data["summary"] = data.pop(alias)
                break

    # technologies field aliases
    if "technologies" not in data:
        for alias in ("tech", "stack", "tech_stack", "technology", "frameworks"):
            if alias in data:
                data["technologies"] = data.pop(alias)
                break

    # structure field aliases
    if "structure" not in data:
        for alias in ("project_structure", "organization", "layout", "architecture"):
            if alias in data:
                data["structure"] = data.pop(alias)
                break

    # If technologies is a string, split on commas
    if isinstance(data.get("technologies"), str):
        data["technologies"] = [t.strip() for t in data["technologies"].split(",") if t.strip()]

    # Validate required fields
    missing = [f for f in ("summary", "technologies", "structure") if f not in data]
    if missing:
        raise LLMParseError(f"LLM response missing required fields: {missing}")

    return {
        "summary": str(data["summary"]),
        "technologies": list(data["technologies"]),
        "structure": str(data["structure"]),
    }
