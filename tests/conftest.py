"""Shared pytest configuration.

`policy/` holds a real user's own race goals and daily availability — exactly
the personal data this repo exists to keep out of git. It is therefore
untracked (see .gitignore) and not shipped; only `policy.example/` is
committed.

Several tests (test_policy.py, test_validate.py, test_schedule.py) call
`load_policy(ROOT)` at *module import time*, so `ROOT/policy/` must already
exist by the time collection imports those modules — an ordinary fixture
runs too late for that. `pytest_configure` runs before collection, so it is
used here instead to materialize `policy/` from `policy.example/` on a
fresh checkout. An existing `policy/` (a real user's own) is never touched.
"""
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def pytest_configure(config):
    policy_dir = ROOT / "policy"
    example_dir = ROOT / "policy.example"
    if not policy_dir.exists():
        shutil.copytree(example_dir, policy_dir)


@pytest.fixture
def mock_load_dotenv(monkeypatch):
    """Mock load_dotenv to only load from environment, respecting monkeypatches.

    This fixture prevents load_dotenv from reading the real .env file during tests,
    allowing tests to verify behavior with missing credentials without interference
    from disk state. Explicitly requested by tests that need it.
    """
    monkeypatch.setattr("coach.config.load_dotenv", lambda *args, **kwargs: None)


# --- The personal-data guard's token source ---------------------------------
#
# `tests/test_no_personal_data.py` and `tests/test_fixtures.py` both assert
# that a set of personal tokens is absent from this tree. The tokens
# themselves are deliberately NOT written down anywhere in git — see that
# module's docstring for why. They are read at runtime from an untracked
# source instead, and both guards share this loader so there is exactly one
# definition of "the token list" to configure.

BANNED_TOKENS_FILE = ROOT / ".banned-tokens"
BANNED_TOKENS_ENV = "COACH_BANNED_TOKENS"

UNCONFIGURED_SKIP_REASON = (
    f"no personal-data tokens configured, so this guard has nothing to look "
    f"for. Configure it by writing one token per line into {BANNED_TOKENS_FILE.name} "
    f"in the repo root (blank lines and #-comments ignored; the file is "
    f"gitignored), and/or by setting {BANNED_TOKENS_ENV} to a comma-separated "
    f"list. Anyone republishing this tree from a private predecessor should do "
    f"this before pushing."
)


def load_banned_tokens() -> tuple[str, ...]:
    """The personal tokens to search for, from the environment and/or file.

    Returns an empty tuple when nothing is configured; callers skip in that
    case rather than passing vacuously. Order is preserved and duplicates
    are collapsed so a token listed in both sources is checked once.
    """
    raw: list[str] = []
    env = os.environ.get(BANNED_TOKENS_ENV, "")
    raw += env.split(",")
    if BANNED_TOKENS_FILE.exists():
        raw += BANNED_TOKENS_FILE.read_text(encoding="utf-8").splitlines()

    tokens: list[str] = []
    for line in raw:
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        if token not in tokens:
            tokens.append(token)
    return tuple(tokens)
