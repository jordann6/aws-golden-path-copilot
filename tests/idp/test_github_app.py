"""The App sign-in, with a key made for the test and a fake GitHub."""
import os
import time
import traceback

import jwt
import pytest

from copilot.idp.adapter import submit
from copilot.idp.github_app import AppCredentials
from copilot.idp.outcome import Refused
from copilot.idp.pull_request import GitHubPullRequest

from test_pull_request import GRANTED, TOKEN, FakeGitHub


def test_the_proof_and_the_limits_asked_for(key_file, private_key):
    github = FakeGitHub("a" * 40)
    token = AppCredentials("12345", str(key_file)).token(github)
    assert token.header() == f"Bearer {TOKEN}"
    (get, where, proof, _), (post, _, _, body) = github.proofs
    assert (get, where, post) == ("GET", "/repos/jordann6/idp-platform/installation", "POST")
    assert body == {"repositories": ["idp-platform"],
                    "permissions": {"contents": "write", "pull_requests": "write"}}
    claims = jwt.decode(proof.header().removeprefix("Bearer "), private_key.public_key(),
                        algorithms=["RS256"], issuer="12345")
    assert claims["iat"] <= time.time() and claims["exp"] - claims["iat"] <= 600


@pytest.mark.parametrize("change", [
    {"permissions": {**GRANTED["permissions"], "administration": "write"}},
    {"permissions": {**GRANTED["permissions"], "workflows": "write"}},
    {"permissions": {**GRANTED["permissions"], "metadata": "write"}},
    {"permissions": {"contents": "write"}}, {"permissions": None},
    {"repositories": []}, {"repositories": None}, {"repositories": ["x"]},
    {"repositories": GRANTED["repositories"] + [{"full_name": "jordann6/other"}]},
    {"token": "ghp_" + "a" * 36}, {"token": "github_pat_a"}, {"token": None}, {"token": "ghs_a\nb"},
])
def test_any_other_grant_is_refused(key_file, change):
    github = FakeGitHub("a" * 40)
    github.granted = {**GRANTED, **change}
    with pytest.raises(Refused) as e:
        AppCredentials("12345", str(key_file)).token(github)
    assert e.value.rule == "github-app"


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o400, 0o700])
def test_the_key_file_must_be_mode_600(key_file, mode):
    key_file.chmod(mode)
    with pytest.raises(Refused):
        AppCredentials("12345", str(key_file))


def test_the_key_file_must_be_a_regular_file_of_this_user(key_file, tmp_path, monkeypatch):
    link, pipe = tmp_path / "link", tmp_path / "pipe"
    link.symlink_to(key_file)
    os.mkfifo(pipe, 0o600)
    for path in (link, pipe, tmp_path, tmp_path / "missing", ""):
        with pytest.raises(Refused):
            AppCredentials("12345", str(path))
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(Refused):
        AppCredentials("12345", str(key_file))


@pytest.mark.parametrize("app_id", ["", "abc", "1 2", "1\n", None])
def test_the_app_id_is_a_number(key_file, app_id):
    with pytest.raises(Refused):
        AppCredentials(app_id, str(key_file))


def test_a_bad_key_is_not_described(key_file):
    key_file.write_text("-----BEGIN RSA PRIVATE KEY-----\nSECRETKEY\n-----END RSA PRIVATE KEY-----\n")
    with pytest.raises(Refused) as e:
        AppCredentials("12345", str(key_file))
    assert "SECRETKEY" not in "".join(traceback.format_exception(e.value))


def test_the_token_is_asked_for_late_and_not_kept(key_file, ask, platform):
    github = FakeGitHub(platform.commit)
    opener = GitHubPullRequest(AppCredentials("12345", str(key_file)), github)
    assert github.proofs == []
    assert submit(ask(), opener).kind == "proposal"
    assert len(github.proofs) == 2 and opener._token is None
    github.fail_on = ("GET", "/git/ref/heads/main")
    assert submit(ask(), opener).kind == "refused" and opener._token is None
