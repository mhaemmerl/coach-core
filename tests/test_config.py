"""Settings are constructed explicitly from a caller-supplied root.

The engine must not read the process working directory. That belongs to the
CLI, which is the only place a "current directory" is meaningful.
"""
import pytest

from coach.config import BASE_URL, MissingCredentials, Settings


def test_from_env_reads_credentials(tmp_path, monkeypatch, mock_load_dotenv):
    monkeypatch.setenv("ICU_API_KEY", "k")
    monkeypatch.setenv("ICU_ATHLETE_ID", "i1")
    s = Settings.from_env(tmp_path)
    assert s.api_key == "k"
    assert s.athlete_id == "i1"
    assert s.base_url == BASE_URL


def test_missing_credentials_names_both_variables_and_the_root(tmp_path, monkeypatch, mock_load_dotenv):
    monkeypatch.delenv("ICU_API_KEY", raising=False)
    monkeypatch.delenv("ICU_ATHLETE_ID", raising=False)
    with pytest.raises(MissingCredentials) as exc:
        Settings.from_env(tmp_path)
    msg = str(exc.value)
    assert "ICU_API_KEY" in msg
    assert "ICU_ATHLETE_ID" in msg
    assert str(tmp_path) in msg


def test_api_key_is_not_in_the_repr():
    s = Settings(api_key="super-secret", athlete_id="i1")
    assert "super-secret" not in repr(s)


def test_config_module_exposes_no_repo_root():
    """repo_root() was a hidden global read of the process working directory."""
    import coach.config as cfg
    assert not hasattr(cfg, "repo_root")
