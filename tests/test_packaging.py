"""The package must be importable and declare its console script."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_package_imports():
    import coach
    assert coach is not None


def test_console_script_points_at_the_cli():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert data["project"]["scripts"]["coach"] == "coach.cli:main"


def test_requires_python_floor_is_312():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert data["project"]["requires-python"] == ">=3.12"


def test_runtime_dependencies_are_exactly_the_four_declared():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    names = sorted(d.split(">=")[0] for d in data["project"]["dependencies"])
    assert names == ["PyYAML", "httpx", "pydantic", "python-dotenv"]
