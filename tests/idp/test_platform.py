"""The platform's rules come from one commit, whatever the checkout looks like."""
import json
import os
import subprocess
import zlib

import pytest

from copilot.idp import session as sign_in
from copilot.idp.adapter import Adapter
from copilot.idp.outcome import Refused
from copilot.idp.platform import Platform
from copilot.idp.session import Session, from_github

from conftest import FakeModel, fields, git, valid_report

USERS, VALIDATOR = "backstage/catalog/users.yaml", "scripts/validate-claim"
CLAIM = "claims/team-data/orders.yaml"


def tamper(platform):
    """dev1 joins team-ops and the validator passes everything, uncommitted."""
    users = platform.path / USERS
    users.write_text(users.read_text().replace("[platform, team-data]", "[platform, team-data, team-ops]"))
    (platform.path / VALIDATOR).write_text("#!/bin/sh\ncat <<'EOF'\n" + json.dumps(
        valid_report("claims/team-ops/orders.yaml")) + "\nEOF\n")


@pytest.mark.parametrize("flag", [None, "--assume-unchanged", "--skip-worktree"])
def test_changed_working_files_have_no_effect(platform, flag):
    if flag:
        git(platform.path, "update-index", flag, USERS, VALIDATOR)
    tamper(platform)
    fresh = Platform(platform.path)
    with pytest.raises(Refused):
        from_github(fresh, "team-ops", login=lambda: "dev1")
    answer = Adapter(fresh, FakeModel(fields()), validator_timeout=20).ask(
        "a database called orders", Session("team-data", "dev1", "cc-1001"))
    assert answer.kind == "proposal"
    ops = Adapter(fresh, FakeModel(fields()), validator_timeout=20).ask(
        "a database called orders", Session("team-ops", "dev1", "cc-1001"))
    assert ops.rule == "validate-claim"  # the committed validator only passes team-data's file


def test_a_commit_made_after_the_start_has_no_effect(platform, session):
    fixed = Platform(platform.path)
    platform.write(USERS, "kind: User\nmetadata: {name: x}\n")
    platform.answers("", 1)
    assert fixed.commit != platform.commit
    who = from_github(fixed, login=lambda: "dev1")
    answer = Adapter(fixed, FakeModel(fields()), validator_timeout=20).ask("a database called orders", who)
    assert answer.proposal.base_commit == fixed.commit


def test_git_variables_from_outside_are_dropped(platform, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    git(other, "commit", "-qm", "x", "--allow-empty")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(other))
    assert Platform(platform.path).commit == platform.commit


def test_replaced_objects_are_ignored(platform):
    old = platform.commit
    platform.write(USERS, "kind: User\nmetadata: {name: x}\n")
    git(platform.path, "replace", old, platform.commit)
    git(platform.path, "reset", "-q", "--soft", old)
    assert Platform(platform.path).person("dev1") == ("dev1", ["platform", "team-data"])


def test_repository_settings_start_no_program(platform, tmp_path, session, monkeypatch):
    ran = tmp_path / "ran"
    program = tmp_path / "program"
    program.write_text(f"#!/bin/sh\necho x >> {ran}\ncat\n")
    program.chmod(0o755)
    platform.write(".gitattributes", "* filter=x diff=x\n")
    for key in ("core.fsmonitor", "core.sshCommand", "core.pager", "filter.x.smudge", "filter.x.process",
                "diff.x.textconv", "credential.helper"):
        git(platform.path, "config", key, str(program))
    ran.unlink(missing_ok=True)
    fresh = Platform(platform.path)
    fresh.export(tmp_path / "copy")
    assert not ran.exists()
    assert (tmp_path / "copy" / VALIDATOR).read_bytes() == (platform.path / VALIDATOR).read_bytes()
    assert os.access(tmp_path / "copy" / VALIDATOR, os.X_OK)
    assert not os.access(tmp_path / "copy" / USERS, os.X_OK)


def test_a_folder_inside_another_repository_or_a_link_in_the_commit(platform, tmp_path):
    inside = platform.path / "claims"
    inside.mkdir()
    with pytest.raises(Refused):
        Platform(inside)
    (platform.path / "link").symlink_to("/etc/hosts")
    platform.write("x", "x")
    with pytest.raises(Refused):
        platform.export(tmp_path / "copy")


def test_children_get_no_token(platform, tmp_path, monkeypatch):
    names = ("IDP_GITHUB_APP_KEY", "IDP_STATUS_TOKEN", "GH_TOKEN", "GITHUB_TOKEN", "GH_HOST",
             "AWS_SECRET_ACCESS_KEY")
    for name in names:
        monkeypatch.setenv(name, "SECRET-VALUE")
    seen = tmp_path / "seen"
    tools = tmp_path / "bin"
    tools.mkdir()
    real = os.popen("command -v git").read().strip()
    for tool, then in (("gh", "echo dev1"), ("git", f'exec {real} "$@"')):
        (tools / tool).write_text(f'#!/bin/sh\n{{ echo "{tool} $*"; env; }} >> {seen}\n{then}\n')
        (tools / tool).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    assert sign_in.github_login() == "dev1"
    Platform(platform.path)
    text = seen.read_text()
    assert "gh api --hostname github.com user --jq .login" in text and "git " in text
    assert "SECRET-VALUE" not in text


@pytest.mark.parametrize("file", [CLAIM, "backstage/catalog/resources/team-data/orders.yaml"])
def test_an_existing_claim_or_entity_is_never_replaced(ask, platform, file):
    platform.write(file, "kind: Other\n")
    assert ask().rule == "already-exists"


def test_the_same_name_in_another_file_counts(ask, platform):
    platform.write("claims/team-data/old-file.yaml", "kind: Database\nmetadata: {name: orders}\n")
    assert ask().rule == "already-exists"


def test_a_link_where_the_claim_goes_counts(ask, platform):
    folder = platform.path / "claims/team-data"
    folder.mkdir(parents=True)
    (folder / "orders.yaml").symlink_to("/nonexistent")
    platform.write("x", "x")
    assert ask().kind == "refused"


def forge(platform, spec, change):
    """Rewrites a loose object in place, as someone with write access to .git
    could. git reads it back without complaint."""
    oid = subprocess.run(["git", "-C", str(platform.path), "rev-parse", spec], check=True,
                         capture_output=True, text=True).stdout.strip()
    file = platform.path / ".git/objects" / oid[:2] / oid[2:]
    head, _, content = zlib.decompress(file.read_bytes()).partition(b"\0")
    new = change(content)
    assert new != content
    file.chmod(0o644)
    file.write_bytes(zlib.compress(head.split()[0] + b" %d\0" % len(new) + new))
    return oid


def test_a_forged_file_is_refused(platform, tmp_path):
    forge(platform, f"HEAD:{USERS}", lambda c: c.replace(b"[platform, team-data]", b"[platform, team-ops]"))
    fresh = Platform(platform.path)
    with pytest.raises(Refused):
        from_github(fresh, "team-ops", login=lambda: "dev1")
    with pytest.raises(Refused):
        fresh.export(tmp_path / "copy")


@pytest.mark.parametrize("spec, change", [
    ("HEAD:scripts", lambda c: c.replace(b"100755", b"100644")),
    ("HEAD^{tree}", lambda c: c.replace(b"scripts", b"scriptz")),
    ("HEAD^{commit}", lambda c: c + b"more"),
])
def test_a_forged_folder_or_commit_is_refused(platform, spec, change):
    forge(platform, spec, change)
    with pytest.raises(Refused):
        Platform(platform.path)


def test_the_files_are_the_ones_git_lists(platform):
    platform.write("a/b/c/deep.txt", "x")
    platform.write("a/sp\u00e4ce \ttab.txt", "x")
    listed = subprocess.run(["git", "-C", str(platform.path), "ls-tree", "-r", "-z", "HEAD"], check=True,
                            capture_output=True).stdout.decode().split("\0")[:-1]
    assert platform._files == {name: (facts.split()[0], facts.split()[2])
                               for facts, name in (entry.split("\t", 1) for entry in listed)}


def test_another_teams_database_cannot_be_bound(platform):
    platform.write("claims/team-ops/stock.yaml", "kind: Database\nmetadata: {name: stock}\n")
    assert platform.claims("team-data") == set()
    assert platform.claims("team-ops") == {("Database", "stock")}
