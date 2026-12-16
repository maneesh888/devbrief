import pytest

from devbrief.core import discovery
from devbrief.core.sources import REGISTRY

pytestmark = pytest.mark.integration


def test_discovery_runs_against_real_machine_state():
    projects = discovery.discover_projects()
    assert isinstance(projects, dict)
    for repo_root, files in projects.items():
        assert repo_root
        assert len(files) > 0


def test_sources_registry_runs_against_real_machine_state():
    assert REGISTRY
    for name, module in REGISTRY.items():
        projects = module.discover_projects()
        assert isinstance(projects, dict), name
        for repo_root, files in projects.items():
            assert repo_root
            assert len(files) > 0
