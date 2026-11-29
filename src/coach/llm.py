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

from coach.planner import PlannerError

DEFAULT_MODEL = "sonnet"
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


def provider_from_env() -> LlmProvider:
    """Select a provider from ``COACH_LLM``. Defaults to the claude CLI."""
    name = os.environ.get("COACH_LLM", "claude-cli")
    if name == "claude-cli":
        return ClaudeCliProvider()
    raise ValueError(
        f"unknown COACH_LLM provider {name!r}; supported: claude-cli"
    )
