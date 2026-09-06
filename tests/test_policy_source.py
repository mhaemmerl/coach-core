"""PolicySource decouples the engine from a filesystem layout.

The engine must never reach for a directory itself: a server planning for many
athletes has no per-athlete policy directory. YamlPolicySource preserves
today's behaviour for the CLI; anything else can implement the protocol.
"""
from pathlib import Path

import pytest

from coach.policy import Policy, PolicyError, YamlPolicySource

EXAMPLE = Path(__file__).resolve().parents[1] / "policy.example"


def test_yaml_policy_source_loads_the_example_policy(tmp_path):
    target = tmp_path / "policy"
    target.mkdir()
    for f in EXAMPLE.iterdir():
        (target / f.name).write_text(f.read_text())
    policy = YamlPolicySource(tmp_path).load()
    assert isinstance(policy, Policy)
    assert policy.principles.max_weekly_ramp_pct == 10
    assert policy.principles.min_rest_days_per_week == 1


def test_yaml_policy_source_names_the_directory_it_searched(tmp_path):
    with pytest.raises(PolicyError) as exc:
        YamlPolicySource(tmp_path).load()
    assert str(tmp_path) in str(exc.value)


def test_a_stub_source_satisfies_the_protocol(tmp_path):
    target = tmp_path / "policy"
    target.mkdir()
    for f in EXAMPLE.iterdir():
        (target / f.name).write_text(f.read_text())
    loaded = YamlPolicySource(tmp_path).load()

    class InMemoryPolicySource:
        def load(self) -> Policy:
            return loaded

    # Structural typing: no inheritance needed.
    source = InMemoryPolicySource()
    assert source.load() is loaded
