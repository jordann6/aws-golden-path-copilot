"""Compares our copies with a real idp-platform checkout. Skipped unless
IDP_PLATFORM_DIR points at one."""
import json
import os
import re
from pathlib import Path

import pytest
import yaml

from copilot.idp.claim import PLATFORM_REPO, RUNBOOK, render
from copilot.idp.platform import Platform
from copilot.idp.pricing import table
from copilot.idp.request import Request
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


def test_prices_are_the_platforms():
    theirs = json.loads((Path(ROOT) / "backstage/app/packages/backend/src/serviceStatus/prices.json").read_text())
    assert json.loads(json.dumps(table(), default=str)) == theirs


@pytest.mark.parametrize("capability, file", [("database", "${{ values.name }}.yaml"),
                                              ("webservice", "${{ values.name }}.webservice.yaml")])
def test_entities_carry_what_the_backstage_templates_write(session, capability, file):
    """The platform's pages read these fields, whoever wrote the entity."""
    skeleton = (Path(ROOT) / f"backstage/templates/{capability}/skeleton-entity" / file).read_text()
    image = "public.ecr.aws/l1l7k5g9/idp-platform-apps/team-data.shop@sha256:" + "ab" * 32
    request = Request("create", capability, "shop", visibility="public", image=image)
    ours = yaml.safe_load(list(render(request, session, "aws").values())[1])["metadata"]
    block = re.search(r"^  annotations:\n((?:    .*\n)+)", skeleton, re.M)[1]
    assert set(ours["annotations"]) == set(re.findall(r"^    ([^\s:]+):", block, re.M))
    links = re.findall(r"^    - url: (\S+)\n      title: (.+)$", skeleton, re.M)
    assert [(link["url"], link["title"]) for link in ours.get("links", [])] == links


def test_the_runbook_exists():
    path = RUNBOOK.removeprefix(f"https://github.com/{PLATFORM_REPO}/blob/main/")
    assert (Path(ROOT) / path).is_file()
