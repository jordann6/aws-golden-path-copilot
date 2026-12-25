"""Renders the claim and its catalog entity, as the Backstage templates do.

Every value was checked by request.py or comes from the session, so plain
string templates are enough. The result is plain ASCII YAML with no anchors,
tags, merge keys or nulls, and `_checked` proves it before anyone sees it.
"""
from __future__ import annotations

import re

import yaml

from .outcome import Refused
from .request import Request
from .session import Session

PLATFORM_REPO = "jordann6/idp-platform"
# One page for every web service, linked by the Backstage templates too.
RUNBOOK = f"https://github.com/{PLATFORM_REPO}/blob/main/docs/runbooks/webservice.md"
NUMBER = re.compile(r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?")
KINDS = {"database": "Database", "webservice": "WebService"}


def paths(team: str, capability: str, name: str) -> tuple[str, str]:
    """The only two files a request may add."""
    file = f"{name}.yaml" if capability == "database" else f"{name}.webservice.yaml"
    return f"claims/{team}/{file}", f"backstage/catalog/resources/{team}/{file}"


def render(request: Request, session: Session, cloud: str) -> dict[str, str]:
    claim_path, entity_path = paths(session.team, request.capability, request.name)
    build = _database if request.capability == "database" else _webservice
    claim, entity = build(request, session, cloud, claim_path)
    return {claim_path: _checked(claim, KINDS[request.capability], request, session),
            entity_path: _checked(entity, None, request, session)}


def _head(r: Request, s: Session, cloud: str) -> str:
    return f"""\
# Written by the platform copilot.
apiVersion: platform.jordandesigns.io/v1alpha1
kind: {KINDS[r.capability]}
metadata:
  name: {r.name}
  namespace: {s.team}
spec:
  crossplane:
    compositionSelector:
      matchLabels:
        platform.jordandesigns.io/cloud: {cloud}
"""


def _entity_head(r: Request, s: Session, cloud: str, claim: str, kind: str, what: str) -> str:
    return f"""\
# Written by the platform copilot next to the claim it describes.
apiVersion: backstage.io/v1alpha1
kind: {kind}
metadata:
  name: {s.team}-{r.name}
  title: {r.name}
  description: {what} {r.name} for {s.team}, requested through the platform copilot.
  annotations:
    backstage.io/source-location: url:https://github.com/{PLATFORM_REPO}/tree/main/claims/{s.team}/
    platform.jordandesigns.io/claim: {claim}
    platform.jordandesigns.io/cloud: {cloud}
    platform.jordandesigns.io/size: {r.size}
"""


def _database(r: Request, s: Session, cloud: str, path: str) -> tuple[str, str]:
    # Retain is the platform default. Deleting the claim then keeps the data.
    claim = _head(r, s, cloud) + f"""\
  size: {r.size}
  region: us-east
  owner: {s.user}
  costCenter: {s.cost_center}
  environment: {r.environment}
  deletionPolicy: Retain
"""
    entity = _entity_head(r, s, cloud, path, "Resource", "PostgreSQL database") + f"""\
    platform.jordandesigns.io/requested-by: {s.user}
  tags:
    - postgres
    - {cloud}
spec:
  type: database
  owner: group:default/{s.team}
  system: databases
"""
    return claim, entity


def health_path(r: Request) -> str:
    """Images built from the service template report ready once their database
    answers. Without a database that never happens, so the default is used."""
    return "/healthz/ready" if r.database else "/"


def _webservice(r: Request, s: Session, cloud: str, path: str) -> tuple[str, str]:
    claim = _head(r, s, cloud) + f"""\
  image: {r.image}
  port: 8080
  healthPath: {health_path(r)}
  size: {r.size}
  visibility: {r.visibility}
  maxInstances: 1
  region: us-east
  owner: {s.user}
  costCenter: {s.cost_center}
  environment: {r.environment}
"""
    entity = _entity_head(r, s, cloud, path, "Component", "Web service") + f"""\
    platform.jordandesigns.io/visibility: {r.visibility}
    platform.jordandesigns.io/requested-by: {s.user}
  links:
    - url: {RUNBOOK}
      title: Runbook
  tags:
    - webservice
    - {cloud}
spec:
  type: service
  lifecycle: {r.environment}
  owner: group:default/{s.team}
  system: webservices
"""
    if r.database:
        claim += f"  databaseRef:\n    name: {r.database}\n"
        entity += f"  dependsOn:\n    - resource:default/{s.team}-{r.database}\n"
    return claim, entity


def _checked(text: str, claim_kind: str | None, r: Request, s: Session) -> str:
    """The last check on our own output. A value YAML would read as a number,
    a null or a structure stops here."""
    def plain(node: object) -> bool:
        if isinstance(node, dict):
            return all(isinstance(k, str) and plain(v) for k, v in node.items())
        if isinstance(node, list):
            return all(plain(v) for v in node)
        # PyYAML reads 1e5 as text and the platform's parser reads a number.
        return type(node) is int or (isinstance(node, str) and not NUMBER.fullmatch(node))

    try:
        tokens = list(yaml.scan(text))
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        tokens, doc = [], None
    special = (yaml.AnchorToken, yaml.AliasToken, yaml.TagToken)
    ok = (text.isascii() and isinstance(doc, dict) and plain(doc)
          and not any(isinstance(t, special) for t in tokens))
    if ok and claim_kind:
        spec = doc["spec"]
        ok = (doc["kind"] == claim_kind and doc["metadata"] == {"name": r.name, "namespace": s.team}
              and spec["owner"] == s.user and spec["costCenter"] == s.cost_center)
    if not ok:
        raise Refused("render", "The claim could not be written safely, so nothing was done.")
    return text
