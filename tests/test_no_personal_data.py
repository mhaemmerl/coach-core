"""Guard: the public tree must carry no personal data.

This repo exists because the private one could not be published as-is. What
made that true was a handful of literal tokens — a real name, a real email
address, a real account id, a real goal race — scattered through the
predecessor's code, fixtures and docs.

**The tokens are not in this file, and must never be put back in it.**

An earlier version of this guard listed them in cleartext and then exempted
itself from its own check. It therefore passed while publishing, in the
public tree, every single thing it existed to keep out — the guard *was*
the leak. Hashing them would not fix that either: a name, a public race
name or a short account id is a low-entropy, guessable string, and a digest
of one is a lookup away from the plaintext, not protection.

So this file ships the *mechanism* and not the *data*. The token list is
read at runtime from sources that are never committed (see
``tests/conftest.py``):

* ``COACH_BANNED_TOKENS`` — a comma-separated list in the environment, and/or
* ``.banned-tokens`` — one token per line in the repo root, blanks and
  ``#`` comments ignored. It is gitignored, and
  ``test_the_token_file_is_never_tracked`` below proves that.

With neither configured there is nothing to search for and these tests
skip. That is the honest outcome: a skipped guard says plainly that it did
not run, whereas a guard that carries the secrets in order to look for them
has already lost. Anyone republishing this tree from a private predecessor
configures the tokens locally and runs the suite before pushing.
"""
import subprocess
from pathlib import Path

import pytest

from tests.conftest import (BANNED_TOKENS_FILE, UNCONFIGURED_SKIP_REASON,
                            load_banned_tokens)

ROOT = Path(__file__).resolve().parents[1]

BANNED = load_banned_tokens()

SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "dist", "build"}
TEXT_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".json", ".toml", ".txt",
                 ".cfg", ".ini", ".sh", ".plist", ".ics", ""}

# The one file that is allowed to contain every banned token, because it *is*
# the token list. Unlike the self-exemption this guard used to carry, this one
# cannot hide anything from a reader of the published repo: the file is
# gitignored and untracked, so exempting it exempts nothing that ships. The
# assertion below (`test_the_token_file_is_never_tracked`) is what makes that
# claim checkable rather than a comment. Matched on the path relative to ROOT,
# so a same-named file under a subdirectory is not silently exempt.
SKIP_FILES = {Path(BANNED_TOKENS_FILE.name)}


def _all_files():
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
        if rel in SKIP_FILES:
            continue
        yield path, rel


def _text_files():
    for path, rel in _all_files():
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        yield path, rel


# Parametrized by index rather than by value: a pytest id is printed on every
# run, including in CI logs and terminal scrollback, and the whole point of
# this file is that these strings do not end up written down anywhere. The
# token still appears in the assertion message of a *failing* case, which is
# where it is genuinely needed.
@pytest.mark.parametrize("index", range(len(BANNED)) or [0])
def test_token_absent_from_the_tree(index):
    if not BANNED:
        pytest.skip(UNCONFIGURED_SKIP_REASON)
    token = BANNED[index]
    filename_hits = []
    content_hits = []

    for _path, rel in _all_files():
        if token in str(rel):
            filename_hits.append(str(rel))

    for path, rel in _text_files():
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
    count = sum(1 for _ in _all_files())
    assert count >= 20, f"expected at least 20 tracked files, found {count}"


def _git_ls_files(*paths: str) -> list[str]:
    """``git ls-files`` for ``paths``, or skip if git cannot answer.

    What matters for the two assertions below is what is *tracked*, not what
    happens to exist on disk. Following the README creates a `.env` (from
    `.env.example`) and running `coach run` once creates `logs/ledger.json`,
    both of which are correct, expected and gitignored. Asserting on
    `Path.exists()` — as this file used to — turned doing what the README
    says into two test failures, teaching a new user that a red suite is
    normal in the one repo where the personal-data guard is the last thing
    they should learn to ignore.
    """
    try:
        proc = subprocess.run(["git", "ls-files", "--", *paths], cwd=ROOT,
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"git is not usable here ({type(exc).__name__}: {exc}), "
                    f"so what is tracked cannot be determined")
    if proc.returncode != 0:
        pytest.skip(f"git ls-files failed ({proc.stderr.strip()}); this is "
                    f"probably not a git checkout")
    return sorted(line for line in proc.stdout.splitlines() if line.strip())


def test_no_dotenv_file_is_tracked():
    assert _git_ls_files(".env") == [], ".env must never be tracked in this repo"


def test_logs_directory_tracks_only_the_gitkeep():
    tracked = _git_ls_files("logs/")
    assert tracked == ["logs/.gitkeep"], (
        f"logs/ should track only .gitkeep, found {tracked}")


def test_the_token_file_is_never_tracked():
    """The exemption in SKIP_FILES is only safe while this holds.

    `.banned-tokens` is the one file this guard does not read, so if it were
    ever committed the guard would be back to publishing exactly what it
    exists to catch — the original bug, in a new place.
    """
    assert _git_ls_files(BANNED_TOKENS_FILE.name) == [], (
        f"{BANNED_TOKENS_FILE.name} holds the personal tokens and must stay "
        f"untracked; it is listed in .gitignore")
