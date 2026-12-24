"""Compares our copies with a real idp-platform checkout. Skipped unless
IDP_PLATFORM_DIR points at one."""
import os
from pathlib import Path

import pytest

from copilot.idp.platform import Platform
from copilot.idp.session import settings

from conftest import SCHEMAS

ROOT = os.environ.get("IDP_PLATFORM_DIR")
pytestmark = pytest.mark.skipif(not ROOT, reason="IDP_PLATFORM_DIR is not set")


def test_schemas_and_examples_are_the_platforms():
    for ours in SCHEMAS.rglob("*.json"):
        assert ours.read_text() == (Path(ROOT) / "contracts" / ours.relative_to(SCHEMAS)).read_text(), ours


def test_settings_match_the_platform():
    assert set(settings()["cost_centers"]) == set(Platform(ROOT).team_clouds())
    deploy = (Path(ROOT) / "backstage/templates/deploy/template.yaml").read_text()
    assert settings()["image_registry"].removesuffix("/idp-platform-apps") in deploy
