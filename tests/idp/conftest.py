"""Fakes for the adapter's four edges. The platform checkout is a real git
repository in a temporary folder, the validator is a script in it that answers
with a contract document, and the model and GitHub are in-memory objects."""
import copy
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from copilot.idp.adapter import Adapter
from copilot.idp.platform import Platform
from copilot.idp.session import Session

SCHEMAS = Path(__file__).parents[2] / "copilot/idp/schemas"
DIGEST = "sha256:" + "ab" * 32
GIT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

GROUPS = """
kind: Group
metadata: {name: platform}
"""
for _team, _cloud in (("team-demo", "aws"), ("team-data", "gcp"), ("team-ops", "azure")):
    GROUPS += f"""---
kind: Group
metadata:
  name: {_team}
  annotations: {{platform.jordandesigns.io/default-cloud: {_cloud}}}
"""
USERS = """
kind: User
metadata: {name: dev1, annotations: {github.com/user-login: Dev1}}
spec: {memberOf: [platform, team-data]}
---
kind: User
metadata: {name: dev2, annotations: {github.com/user-login: dev2}}
spec: {memberOf: [team-data, team-ops]}
"""


def example(name):
    return json.loads((SCHEMAS / "examples" / name).read_text())


def valid_report(claim):
    """The contract's example with every check passed."""
    report = copy.deepcopy(example("validate-claim.refused.json"))
    report.update(result="valid", files=[claim], findings=[])
    for check in report["checks"]:
        check["status"] = "pass"
    return report


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True,
                   env={**os.environ, **GIT})


class FakePlatform(Platform):
    def write(self, path, text, mode=0o644):
        file = self.path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        file.chmod(mode)
        git(self.path, "add", "-A")
        git(self.path, "commit", "-qm", "x", "--allow-empty")
        self.pin()

    def validator(self, script):
        self.write("scripts/validate-claim", "#!/bin/sh\n" + script, 0o755)

    def answers(self, report, code):
        text = report if isinstance(report, str) else json.dumps(report)
        self.validator(f"cat <<'EOF'\n{text}\nEOF\nexit {code}\n")


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    root = tmp_path_factory.mktemp("platform")
    git(root, "init", "-q")
    git(root, "commit", "-qm", "x", "--allow-empty")
    p = FakePlatform(root)
    p.write("backstage/catalog/groups.yaml", GROUPS)
    p.write("backstage/catalog/users.yaml", USERS)
    p.answers(valid_report("claims/team-data/orders.yaml"), 0)
    return root


@pytest.fixture
def platform(template, tmp_path):
    return FakePlatform(shutil.copytree(template, tmp_path / "platform"))


@pytest.fixture
def session():
    return Session("team-data", "dev1", "cc-1001")


def fields(**changes):
    base = {"action": "create", "capability": "database", "name": "orders", "environment": None,
            "size": None, "visibility": None, "database": None, "image_digest": None,
            "names_another_team": False, "names_a_cloud": False, "asks_for_more": False,
            "gives_orders": False}
    return {**base, **changes}


class FakeModel:
    """Stands in for the Bedrock client and records what it was sent."""

    def __init__(self, tool_input=None, stop_reason="tool_use", name="record_request", calls=1,
                 error=None):
        block = SimpleNamespace(type="tool_use", name=name, input=tool_input)
        prose = SimpleNamespace(type="text", text="PROSE FROM THE MODEL")
        self.reply = SimpleNamespace(stop_reason=stop_reason, content=[prose] + [block] * calls)
        self.error, self.sent = error, []
        self.messages = self

    def create(self, **kwargs):
        self.sent.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


@pytest.fixture
def ask(platform, session):
    def run(text="a database called orders", model=None, status=None, who=session, **changes):
        client = model or FakeModel(fields(**changes))
        run.model = client
        return Adapter(platform, client, status, validator_timeout=run.timeout).ask(text, who)
    run.timeout = 20
    return run


@pytest.fixture(scope="session")
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def key_file(private_key, tmp_path):
    path = tmp_path / "app.pem"
    path.write_bytes(private_key.private_bytes(serialization.Encoding.PEM,
                                               serialization.PrivateFormat.TraditionalOpenSSL,
                                               serialization.NoEncryption()))
    path.chmod(0o600)
    return path
