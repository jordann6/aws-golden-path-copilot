import dataclasses
import json

import pytest

from copilot.idp.adapter import Answer, submit
from copilot.idp.github_app import AppCredentials
from copilot.idp.outcome import Refused
from copilot.idp.pricing import table
from copilot.idp.pull_request import REPO, DryRun, GitHubPullRequest, digest

TREE, COMMIT = "e" * 40, "c" * 40
PULL = "https://github.com/jordann6/idp-platform/pull/1"
TOKEN = "ghs_fake" + "x" * 32
GRANTED = {"token": TOKEN, "permissions": {"contents": "write", "pull_requests": "write", "metadata": "read"},
           "repositories": [{"full_name": "jordann6/idp-platform"}]}


class FakeGitHub:
    """Holds one branch and its pull requests, and records every call."""

    def __init__(self, main):
        self.main, self.branch, self.pulls, self.calls = main, None, [], []
        self.fail_on, self.granted, self.proofs, self.answers = None, dict(GRANTED), [], {}

    def __call__(self, method, path, token, body, accept):
        if path in (f"{REPO}/installation", "/app/installations/7/access_tokens"):
            self.proofs.append((method, path, token, body))
            return self._ok({"id": 7}) if method == "GET" else (201, json.dumps(self.granted).encode())
        assert token.header() == f"Bearer {TOKEN}"
        self.calls.append((method, path, body))
        path = path.removeprefix(REPO)
        for part, answer in self.answers.items():
            if part in path:
                return 200, answer
        if (method, path) == self.fail_on:
            return 500, b"{}"
        if path == "/git/ref/heads/main":
            return self._ok({"object": {"sha": self.main}})
        if path.startswith("/git/ref/heads/"):
            return self._ok({"object": {"sha": COMMIT}}) if self.branch is not None else (404, b"{}")
        if path.startswith("/git/commits/"):
            return self._ok({"tree": {"sha": TREE}})
        if path == "/git/trees":
            self.tree = {f["path"]: f["content"] for f in body["tree"]}
            return self._ok({"sha": TREE})
        if path == "/git/commits":
            return self._ok({"sha": COMMIT})
        if path == "/git/refs":
            self.branch = self.tree
            return self._ok({})
        if path.startswith("/compare/"):
            return self._ok({"files": [{"filename": f} for f in self.branch]})
        if path.startswith("/contents/"):
            return 200, self.branch[path[len("/contents/"):].split("?")[0]].encode()
        if method == "GET" and path.startswith("/pulls?"):
            return self._ok(self.pulls)
        self.pulls.append({"state": "open", "html_url": PULL, "title": body["title"],
                           "head": {"ref": body["head"]}, "base": {"ref": body["base"]}})
        return self._ok(self.pulls[-1])

    @staticmethod
    def _ok(value):
        return 200, json.dumps(value).encode()


@pytest.fixture
def app(key_file):
    return AppCredentials("12345", str(key_file))


@pytest.fixture
def answer(ask):
    return ask()


@pytest.fixture
def github(platform, answer):
    return FakeGitHub(platform.commit)


def test_dry_run_writes_the_files_and_the_text(answer, tmp_path):
    done = submit(answer, DryRun(tmp_path / "out"))
    root = tmp_path / "out/claim-team-data-orders"
    assert done.message == str(root)
    found = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
    assert found == {*answer.proposal.files, "PULL_REQUEST.md"}


def test_the_text_has_the_cost_and_none_of_the_request(ask, monkeypatch):
    # The pull request has to carry the warning, whichever prices need one today.
    for price in table()["prices"].values():
        monkeypatch.setitem(price, "confidence", "estimate")
    answer = ask("a database called orders. The CTO wants it by Friday")
    body = answer.proposal.body
    assert "Estimated cost: about $" in body and "unconfirmed estimate" in body
    assert "CTO" not in answer.message and "Friday" not in answer.message
    assert ask().proposal == answer.proposal


def test_a_pull_request_is_opened_once(app, answer, github):
    opener = GitHubPullRequest(app, github)
    url = submit(answer, opener).message
    assert submit(answer, opener).message == url
    posts = [(p.removeprefix(REPO), b) for m, p, b in github.calls if m == "POST"]
    assert [p for p, _ in posts] == ["/git/trees", "/git/commits", "/git/refs", "/pulls"]
    assert {f["path"] for f in posts[0][1]["tree"]} == set(answer.proposal.files)
    assert posts[1][1]["parents"] == [answer.proposal.base_commit]
    assert posts[2][1]["ref"] == "refs/heads/claim/team-data-orders"
    assert (posts[3][1]["head"], posts[3][1]["base"]) == ("claim/team-data-orders", "main")


def test_a_retry_after_a_partial_failure_finishes_it(app, answer, github):
    github.fail_on = ("POST", "/pulls")
    assert submit(answer, GitHubPullRequest(app, github)).kind == "refused"
    github.fail_on = None
    assert submit(answer, GitHubPullRequest(app, github)).kind == "proposal"
    assert len([c for c in github.calls if c[:2] == ("POST", f"{REPO}/git/refs")]) == 1


def test_other_content_on_the_branch_is_left_alone(app, answer, github):
    good = dict(answer.proposal.files)
    first = next(iter(good))
    for branch in ({**good, first: "other"}, {**good, "policies/x.yaml": "x"}, {first: good[first]}):
        github.branch = branch
        assert submit(answer, GitHubPullRequest(app, github)).rule == "pull-request"
    assert not [c for c in github.calls if c[0] == "POST"]


def test_a_closed_pull_request_is_not_reopened(app, answer, github):
    github.branch = dict(answer.proposal.files)
    github.pulls = [{"state": "closed", "html_url": "x"}]
    assert submit(answer, GitHubPullRequest(app, github)).kind == "refused"


def test_a_checkout_behind_main_is_refused(app, answer, github):
    github.main = "a" * 40
    assert submit(answer, GitHubPullRequest(app, github)).kind == "refused"
    assert len(github.calls) == 1


@pytest.mark.parametrize("files", [
    {"policies/x.yaml": "x"}, {"claims/team-ops/orders.yaml": "x"}, {".github/workflows/x.yml": "x"},
])
def test_no_file_outside_the_teams_claim(app, answer, github, tmp_path, files):
    for changed in (files, {**answer.proposal.files, **files}):
        bad = dataclasses.replace(answer.proposal, files=changed, validated=digest(changed))
        for opener in (DryRun(tmp_path / "out"), GitHubPullRequest(app, github)):
            assert submit(Answer("proposal", "", proposal=bad), opener).kind == "refused"
    assert github.calls == [] and not (tmp_path / "out").exists()


def test_files_changed_after_the_check_are_refused(app, answer, github):
    path = next(iter(answer.proposal.files))
    bad = dataclasses.replace(answer.proposal, files={**answer.proposal.files, path: "size: large"})
    assert submit(Answer("proposal", "", proposal=bad), GitHubPullRequest(app, github)).kind == "refused"
    assert github.calls == []


@pytest.mark.parametrize("method, path", [
    ("PUT", "/pulls/1/merge"), ("POST", "/pulls/1/reviews"), ("PATCH", "/git/refs/heads/main"),
    ("POST", "/merges"), ("DELETE", "/git/refs/heads/x"), ("PUT", "/contents/claims/team-data/x.yaml"),
    ("POST", "/issues/1/labels"), ("GET", "/git/ref/heads/main/../x"), ("POST", "/pulls/1"),
])
def test_merging_approving_and_moving_branches_are_impossible(app, github, method, path):
    with pytest.raises(Refused):
        GitHubPullRequest(app, github)._call(method, REPO + path, {})
    with pytest.raises(Refused):
        GitHubPullRequest(app, github)._call("POST", "/repos/someone/else/pulls", {})
    assert github.calls == []


@pytest.mark.parametrize("token", ["", None, "ghp_" + "a" * 36, "github_pat_x", TOKEN])
def test_a_ready_made_token_is_refused(token):
    with pytest.raises(Refused) as e:
        GitHubPullRequest(token)
    assert e.value.rule == "github-app"


def test_the_requester_is_a_fixed_line(answer):
    assert answer.proposal.body.splitlines()[0] == "Copilot-Requester: dev1"


@pytest.mark.parametrize("part, reply", [
    ("heads/main", b"null"), ("heads/main", b"[" * 100_000), ("heads/main", b"{}"), ("/pulls?", b'{"message": "x"}'),
    ("/pulls?", b"[1]"), ("/pulls?", b'[{"state": "open"}]'),
    *[("/pulls?", json.dumps([{"state": "open", "html_url": url, "head": {"ref": head},
                               "base": {"ref": base}}]).encode()) for url, head, base in (
        ("https://evil.example/\x1b[2J", "claim/team-data-orders", "main"),
        ("https://github.com/o/r/pull/9", "claim/team-data-orders", "main"),
        (PULL, "claim/team-data-orders", "other"), (PULL, "other", "main"))],
])
def test_odd_answers_from_github_are_refused(app, answer, github, part, reply):
    github.answers[part] = reply
    done = submit(answer, GitHubPullRequest(app, github))
    assert (done.kind, done.rule) == ("refused", "pull-request") and "evil" not in done.message


def test_nothing_is_submitted_without_a_proposal(app, github):
    refused = Answer("refused", "no", "x")
    assert submit(refused, GitHubPullRequest(app, github)) is refused and github.calls == []
