from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_URL = "https://intervals.icu/api/v1"


class MissingCredentials(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)   # never appears in tracebacks or logs
    athlete_id: str
    base_url: str = BASE_URL

    @classmethod
    def from_env(cls, root: Path) -> "Settings":
        """Load credentials from ``root/.env`` and the environment.

        ``root`` is supplied by the caller. This module deliberately does NOT
        derive it from the process working directory or from ``__file__``:
        the first makes engine behaviour depend on where the process happens
        to have been started, and the second breaks under a non-editable
        install, where the module lives in site-packages.
        """
        load_dotenv(root / ".env")
        key = os.environ.get("ICU_API_KEY")
        athlete = os.environ.get("ICU_ATHLETE_ID")
        missing = [n for n, v in (("ICU_API_KEY", key), ("ICU_ATHLETE_ID", athlete)) if not v]
        if missing:
            raise MissingCredentials(
                f"Missing {', '.join(missing)} in {root / '.env'} (searched "
                f"{root}). Get both from https://intervals.icu/settings "
                f"(Developer Settings)."
            )
        assert key is not None and athlete is not None
        return cls(api_key=key, athlete_id=athlete)
