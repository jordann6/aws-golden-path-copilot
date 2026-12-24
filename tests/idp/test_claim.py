import pytest
import yaml

from copilot.idp.claim import render
from copilot.idp.outcome import Refused
from copilot.idp.request import Request
from copilot.idp.session import Session

IMAGE = "public.ecr.aws/l1l7k5g9/idp-platform-apps/team-data.shop@sha256:" + "ab" * 32


def test_database_files(session):
    files = render(Request("create", "database", "orders"), session, "gcp")
    assert list(files) == ["claims/team-data/orders.yaml",
                           "backstage/catalog/resources/team-data/orders.yaml"]
    claim, entity = (yaml.safe_load(t) for t in files.values())
    assert claim["kind"] == "Database"
    assert claim["metadata"] == {"name": "orders", "namespace": "team-data"}
    assert claim["spec"]["crossplane"]["compositionSelector"]["matchLabels"] == {
        "platform.jordandesigns.io/cloud": "gcp"}
    assert claim["spec"]["deletionPolicy"] == "Retain"
    assert (claim["spec"]["size"], claim["spec"]["environment"]) == ("small", "dev")
    assert entity["metadata"]["name"] == "team-data-orders"
    assert entity["spec"]["owner"] == "group:default/team-data"


def test_webservice_files_with_and_without_a_database(session):
    web = Request("create", "webservice", "shop", visibility="public", image=IMAGE, database="orders")
    files = render(web, session, "aws")
    assert list(files)[0] == "claims/team-data/shop.webservice.yaml"
    claim, entity = (yaml.safe_load(t) for t in files.values())
    assert claim["spec"]["databaseRef"] == {"name": "orders"}
    assert claim["spec"]["healthPath"] == "/healthz/ready"
    assert entity["spec"]["dependsOn"] == ["resource:default/team-data-orders"]
    files = render(Request("create", "webservice", "shop", visibility="public", image=IMAGE),
                   session, "aws")
    claim, entity = (yaml.safe_load(t) for t in files.values())
    assert "databaseRef" not in claim["spec"] and "dependsOn" not in entity["spec"]


def test_output_is_plain_ascii_yaml(session):
    for text in render(Request("create", "database", "orders"), session, "gcp").values():
        assert text.isascii()
        assert not any(c in text for c in "&*!|>{}[]\t")
        assert "null" not in text and "<<" not in text


@pytest.mark.parametrize("user", ["123", "1e5", "null", "x: y", "x\n  size: large", "caf\u00e9", "&a", "0x10"])
def test_a_value_yaml_would_misread_never_gets_out(user):
    with pytest.raises(Refused) as e:
        render(Request("create", "database", "orders"), Session("team-data", user, "cc-1001"), "gcp")
    assert e.value.rule == "render"
