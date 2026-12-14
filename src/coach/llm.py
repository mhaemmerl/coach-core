"""The LLM port.

A provider is any callable taking a prompt and returning the model's raw text
reply. ``coach.planner`` is strict about the *shape* of that reply and lenient
about surrounding prose, so a provider's only job is to return the text.

One implementation ships. ``ClaudeCliProvider`` shells out to the ``claude``
CLI, which bills against an existing subscription. An API-backed provider
is the natural second one; it is deliberately not written here, because it
would add a dependency the CLI path does not need.
Selection is by the ``COACH_LLM`` environment variable.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Callable, Protocol

import httpx

from coach.config import MissingCredentials
from coach.planner import PlannerError

DEFAULT_MODEL = "sonnet"
DEFAULT_GEMINI_MODEL = "gemini-4-neon"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_TIMEOUT_S = 300


class LlmProvider(Protocol):
    def __call__(self, prompt: str) -> str: ...


class ClaudeCliProvider:
    """Call the ``claude`` CLI. Billed against an existing subscription.

    ``runner`` is injected so tests never spawn a process.
    """

    def __init__(self, model: str = DEFAULT_MODEL,
                 timeout_s: int = DEFAULT_TIMEOUT_S,
                 runner: Callable[[list[str], int], Any] | None = None) -> None:
        self._model = model
        self._timeout_s = timeout_s
        self._runner = runner or self._spawn

    def argv(self, prompt: str) -> list[str]:
        return ["claude", "-p", prompt, "--output-format", "json",
                "--model", self._model]

    @staticmethod
    def _spawn(argv: list[str], timeout: int) -> Any:
        return subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)

    def __call__(self, prompt: str) -> str:
        proc = self._runner(self.argv(prompt), self._timeout_s)
        if proc.returncode != 0:
            parts = [p for p in ((proc.stderr or "").strip(),
                                 (proc.stdout or "").strip()) if p]
            detail = " | ".join(parts)[:400]
            raise PlannerError(f"claude exited {proc.returncode}: {detail}")
        try:
            envelope = json.loads(proc.stdout)
            result = envelope["result"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PlannerError(f"unexpected claude envelope: {exc}") from exc
        if envelope.get("is_error"):
            raise PlannerError(f"claude reported an error: {str(result)[:400]}")
        return str(result)


class GeminiApiProvider:
    """Call the Gemini REST API directly via ``httpx`` (no extra SDK required).

    Authenticates via the ``x-goog-api-key`` header rather than a URL query
    parameter so the key can never appear in HTTP error tracebacks or logs.
    """

    def __init__(self, api_key: str,
                 model: str = DEFAULT_GEMINI_MODEL,
                 timeout_s: float = DEFAULT_TIMEOUT_S,
                 base_url: str = GEMINI_BASE_URL,
                 client: httpx.Client | None = None) -> None:
        self._api_key = api_key
        self._model = model
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout_s)

    def __call__(self, prompt: str) -> str:
        path = f"/models/{self._model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        try:
            resp = self._client.post(
                path,
                headers={"x-goog-api-key": self._api_key},
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise PlannerError(f"gemini request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise PlannerError(
                f"gemini returned {resp.status_code}: {resp.text[:400]}"
            )
        try:
            body = resp.json()
            parts = body["candidates"][0]["content"]["parts"]
            text = "".join(
                p["text"] for p in parts
                if isinstance(p, dict) and "text" in p and not p.get("thought")
            )
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise PlannerError(f"unexpected gemini response: {exc}") from exc
        if not text.strip():
            raise PlannerError("gemini returned an empty response")
        return text


def provider_from_env() -> LlmProvider:
    """Select a provider from ``COACH_LLM`` (``claude-cli`` or ``gemini``)."""
    name = os.environ.get("COACH_LLM", "claude-cli").strip().lower()
    model = os.environ.get("COACH_LLM_MODEL", "").strip()
    if name == "claude-cli":
        return ClaudeCliProvider(model=model or DEFAULT_MODEL)
    if name == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise MissingCredentials(
                "Missing GEMINI_API_KEY in environment or .env. "
                "Create one at https://aistudio.google.com/apikey."
            )
        return GeminiApiProvider(api_key=api_key, model=model or DEFAULT_GEMINI_MODEL)
    raise ValueError(
        f"unknown COACH_LLM provider {name!r}; supported: claude-cli, gemini"
    )
