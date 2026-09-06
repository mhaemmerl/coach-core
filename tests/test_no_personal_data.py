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

# Files that legitimately contain the banned tokens as source text, because
# they *are* the guard (or a sibling guard) asserting the tokens' absence.
# Matched against the path relative to ROOT, not the bare filename, so a
# same-named file added under a different directory is not silently exempt.
CONTENT_EXEMPT = {
    Path("tests/test_no_personal_data.py"),
    Path("tests/test_fixtures.py"),
}


def _all_tracked_files():
    """Yield (path, path_relative_to_ROOT) for every file that counts as
    part of the checked-in tree, regardless of file type.

    Filtering is done on parts of the path *relative to ROOT* — never on
    the absolute path's parts. ROOT is an absolute, resolved path, so an
    absolute path's parts include every ancestor directory of the checkout
    (e.g. a checkout under ~/build/coach-core has "build" as a path part
    with no relation to the repo's own build/ directory). Filtering on
    those would make SKIP_DIRS match ancestors of the repo instead of
    directories inside it, and could skip the entire tree.
    """
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        yield path, rel


def _tracked_text_files():
    for path, rel in _all_tracked_files():
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if rel in CONTENT_EXEMPT:
            continue          # these files name the tokens by necessity
        yield path, rel


@pytest.mark.parametrize("token", BANNED)
def test_token_absent_from_the_tree(token):
    filename_hits = []
    content_hits = []

    for _path, rel in _all_tracked_files():
        if token in str(rel):
            filename_hits.append(str(rel))

    for path, rel in _tracked_text_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if token in text:
            content_hits.append(str(rel))

    assert not filename_hits and not content_hits, (
        f"{token!r} found — as a filename in: {filename_hits}; "
        f"in file contents in: {content_hits}"
    )


def test_walker_visits_a_non_trivial_number_of_files():
    """A file-count floor, independent of any specific bug.

    The token tests above only prove something if the walker actually
    walked the tree. A guard that silently scans zero files still shows
    every parametrized case as passed — a vacuous pass that is worse than
    no guard at all, because it is trusted. Rather than rely on catching
    each specific way the walk can be emptied (a SKIP_DIRS match against
    an ancestor directory, an overzealous filter, a typo in ROOT), assert
    directly that a realistic number of files were visited. The tree
    currently holds on the order of 50 tracked files; 20 is a floor well
    below that, chosen to fail loudly on "we scanned almost nothing"
    while tolerating legitimate tree growth or shrinkage.
    """
    count = sum(1 for _ in _all_tracked_files())
    assert count >= 20, f"expected at least 20 tracked files, found {count}"


def test_no_dotenv_file_is_tracked():
    assert not (ROOT / ".env").exists(), ".env must never exist in this repo"


def test_logs_directory_holds_only_the_gitkeep():
    contents = sorted(p.name for p in (ROOT / "logs").iterdir())
    assert contents == [".gitkeep"], f"logs/ should be empty, found {contents}"
