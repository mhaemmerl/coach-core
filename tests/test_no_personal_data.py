"""Guard: the public tree must carry no personal data.

This repo exists because the private one could not be published as-is. The
tokens below are the ones that made that true. If this test ever fails, do not
weaken it — remove the data.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

BANNED = (
    "Redacted", "redacted", "redacted",
    "Example Marathon", "redacted@example.invalid",
    "i000000000",
)

SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "dist", "build"}
TEXT_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".json", ".toml", ".txt",
                 ".cfg", ".ini", ".sh", ".plist", ".ics", ""}


def _tracked_text_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.name == "test_no_personal_data.py":
            continue          # this file names the tokens by necessity
        if path.name == "test_fixtures.py":
            continue          # this file asserts absence of the same tokens
        yield path


@pytest.mark.parametrize("token", BANNED)
def test_token_absent_from_the_tree(token):
    hits = []
    for path in _tracked_text_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if token in text:
            hits.append(str(path.relative_to(ROOT)))
    assert not hits, f"{token!r} found in: {hits}"


def test_no_dotenv_file_is_tracked():
    assert not (ROOT / ".env").exists(), ".env must never exist in this repo"


def test_logs_directory_holds_only_the_gitkeep():
    contents = sorted(p.name for p in (ROOT / "logs").iterdir())
    assert contents == [".gitkeep"], f"logs/ should be empty, found {contents}"
