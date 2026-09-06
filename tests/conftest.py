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
from pathlib import Path
import shutil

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
