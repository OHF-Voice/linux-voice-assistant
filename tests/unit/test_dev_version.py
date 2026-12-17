"""Tests for script/dev_version, the package version of docker-compose.dev.yml."""

from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

_SCRIPT = Path(__file__).parents[2] / "script" / "dev_version"


@pytest.fixture(name="dev_version")
def fixture_dev_version() -> ModuleType:
    loader = SourceFileLoader("dev_version", str(_SCRIPT))
    spec = spec_from_loader("dev_version", loader)
    assert spec is not None
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_local_scheme_after_tag_has_commit_and_label(dev_version: ModuleType) -> None:
    version = SimpleNamespace(distance=26, short_node="g9d24569", dirty=True)

    assert dev_version.development_local_scheme(version) == "+g9d24569.development"


def test_local_scheme_on_tag_has_only_label(dev_version: ModuleType) -> None:
    version = SimpleNamespace(distance=0, short_node="g9d24569", dirty=False)

    assert dev_version.development_local_scheme(version) == "+development"


def test_local_scheme_without_commit_has_only_label(dev_version: ModuleType) -> None:
    version = SimpleNamespace(distance=3, short_node=None, dirty=False)

    assert dev_version.development_local_scheme(version) == "+development"


def test_fallback_version_is_marked_as_development(dev_version: ModuleType) -> None:
    assert dev_version.FALLBACK_VERSION == "0+development"
