"""The LLM is a swappable provider, not a hard-coded subprocess.

A self-hoster must be able to run this without the author's CLI subscription,
and a server must be able to use an API key instead of spawning a process.
"""
import pytest

from coach.llm import ClaudeCliProvider, LlmProvider, provider_from_env
from coach.planner import PlannerError


def test_a_plain_callable_satisfies_the_protocol():
    def fake(prompt: str) -> str:
        return '{"sessions": []}'

    provider: LlmProvider = fake
    assert provider("anything") == '{"sessions": []}'


def test_claude_cli_provider_builds_the_expected_argv():
    provider = ClaudeCliProvider(model="sonnet")
    assert provider.argv("hello") == [
        "claude", "-p", "hello", "--output-format", "json", "--model", "sonnet",
    ]


def test_claude_cli_provider_reports_a_non_zero_exit_as_planner_error():
    class Proc:
        returncode = 2
        stdout = ""
        stderr = "boom"

    provider = ClaudeCliProvider(runner=lambda argv, timeout: Proc())
    with pytest.raises(PlannerError) as exc:
        provider("prompt")
    assert "boom" in str(exc.value)


def test_claude_cli_provider_unwraps_the_json_envelope():
    class Proc:
        returncode = 0
        stdout = '{"result": "the plan", "is_error": false}'
        stderr = ""

    provider = ClaudeCliProvider(runner=lambda argv, timeout: Proc())
    assert provider("prompt") == "the plan"


def test_claude_cli_provider_raises_when_the_envelope_reports_an_error():
    class Proc:
        returncode = 0
        stdout = '{"result": "rate limited", "is_error": true}'
        stderr = ""

    provider = ClaudeCliProvider(runner=lambda argv, timeout: Proc())
    with pytest.raises(PlannerError):
        provider("prompt")


def test_provider_from_env_defaults_to_the_cli(monkeypatch):
    monkeypatch.delenv("COACH_LLM", raising=False)
    assert isinstance(provider_from_env(), ClaudeCliProvider)


def test_provider_from_env_rejects_an_unknown_provider(monkeypatch):
    monkeypatch.setenv("COACH_LLM", "nope")
    with pytest.raises(ValueError) as exc:
        provider_from_env()
    assert "nope" in str(exc.value)


@pytest.mark.parametrize("stdout,error_fragment", [
    ("not json at all {", "Expecting"),
    ('{"some_key": "value"}', "result"),
    ('["not", "a", "dict"]', "indices"),
])
def test_claude_cli_provider_raises_on_malformed_envelope(stdout, error_fragment):
    class Proc:
        returncode = 0
        stderr = ""

    proc = Proc()
    proc.stdout = stdout
    provider = ClaudeCliProvider(runner=lambda argv, timeout: proc)
    with pytest.raises(PlannerError) as exc:
        provider("prompt")
    error_message = str(exc.value)
    assert "unexpected claude envelope" in error_message
    assert error_fragment in error_message
