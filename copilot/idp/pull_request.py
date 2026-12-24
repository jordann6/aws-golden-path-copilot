"""Where a checked proposal goes. The default writes it to a local folder.

GitHubPullRequest opens a real pull request and is used only when a person
passes --open-pr and the copilot's GitHub App is configured (github_app.py). It
can add two files on a new branch and open the pull request. It has no way to
merge, approve, or move an existing branch, because `_call` refuses any request
not listed in ALLOWED.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Protocol

from .claim import KINDS, PLATFORM_REPO, paths
from .github_app import AppCredentials
from .outcome import Refused
from .safe import Secret, read_json
from .status import NoRedirect

API = "https://api.github.com"
REPO = f"/repos/{PLATFORM_REPO}"
OWNER = PLATFORM_REPO.split("/")[0]
MAX_BYTES = 8 * 1024 * 1024
PULL_URL = re.compile(rf"https://github\.com/{re.escape(PLATFORM_REPO)}/pull/[0-9]{{1,9}}")


@dataclass(frozen=True)
class Proposal:
    team: str
    capability: str
    name: str
    files: dict[str, str]
    title: str
    body: str
    base_commit: str
    validated: str  # digest of the files the validator passed

    @property
    def branch(self) -> str:
        # The same name Backstage uses, so two requests for one name collide.
        prefix = "claim" if self.capability == "database" else "webservice"
        return f"{prefix}/{self.team}-{self.name}"


def digest(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def guard(p: Proposal) -> None:
    """Holds for every opener. Only this team's claim and its entity, and only
    the bytes the validator passed."""
    if p.capability not in KINDS or set(p.files) != set(paths(p.team, p.capability, p.name)):
        raise Refused("pull-request", "The proposal touches a file outside your team's claim.")
    if digest(p.files) != p.validated:
        raise Refused("pull-request", "The files changed after they were checked.")


class PullRequests(Protocol):
    def open(self, proposal: Proposal) -> str:
        """Returns where the proposal can be read."""


class DryRun:
    """Writes the files and the pull request text. Contacts nothing."""

    def __init__(self, folder: Path):
        self.folder = folder

    def open(self, proposal: Proposal) -> str:
        guard(proposal)
        root = self.folder / proposal.branch.replace("/", "-")
        for path, text in proposal.files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
        (root / "PULL_REQUEST.md").write_text(f"# {proposal.title}\n\n{proposal.body}\n", "utf-8")
        return str(root)


_NAME = r"[a-z0-9-]+"
_BRANCH = rf"(?:claim|webservice)/{_NAME}"
ALLOWED = [(method, re.compile(re.escape(REPO) + pattern)) for method, pattern in (
    ("GET", rf"/git/ref/heads/(?:main|{_BRANCH})"),
    ("GET", r"/git/commits/[a-f0-9]{40}"),
    ("GET", rf"/compare/main\.\.\.{_BRANCH}"),
    ("GET", rf"/contents/(?:claims|backstage/catalog/resources)/{_NAME}/{_NAME}(?:\.webservice)?\.yaml"
            rf"\?ref={_BRANCH}"),
    ("GET", rf"/pulls\?state=all&head={OWNER}:{_BRANCH}"),
    ("POST", r"/git/trees"),
    ("POST", r"/git/commits"),
    ("POST", r"/git/refs"),
    ("POST", r"/pulls"),
)]


def http(method: str, path: str, token: Secret, body: dict | None, accept: str) -> tuple[int, bytes]:
    request = urllib.request.Request(
        API + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": token.header(), "Accept": accept,
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "platform-copilot"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as reply:  # nosec B310
            code, answer, missing = reply.status, reply.read(MAX_BYTES + 1), reply.length
    except urllib.error.HTTPError as e:
        return e.code, b"{}"
    except HTTPException:
        raise OSError("the reply was cut off") from None
    if len(answer) > MAX_BYTES or missing:
        raise OSError("the reply was too large or cut off")
    return code, answer


def _failed() -> Refused:
    return Refused("pull-request", "GitHub did not complete the request. No pull request was "
                   "confirmed, and sending the same request again is safe.")


class GitHubPullRequest:
    """Takes App credentials and nothing else, so a personal token cannot be used."""

    def __init__(self, credentials: AppCredentials, send=http):
        if not isinstance(credentials, AppCredentials):
            raise Refused("github-app", "Only the copilot's GitHub App can open a pull request. A "
                          "personal token is refused.")
        self._credentials, self._send = credentials, send
        self._token: Secret | None = None

    def _call(self, method: str, path: str, body: dict | None = None, ok=(200, 201), raw=False):
        """Returns the decoded reply, or None for a 404 the caller allowed."""
        if not any(m == method and p.fullmatch(path) for m, p in ALLOWED):
            raise Refused("pull-request", "That GitHub operation is not allowed.")
        accept = "application/vnd.github.raw+json" if raw else "application/vnd.github+json"
        try:
            code, reply = self._send(method, path, self._token, body, accept)
            if code not in ok:
                raise _failed()
            if code == 404:
                return None
            return reply.decode("utf-8") if raw else read_json(reply)
        except (OSError, ValueError):
            raise _failed() from None

    def open(self, proposal: Proposal) -> str:
        guard(proposal)
        self._token = self._credentials.token(self._send)
        try:
            return self._open(proposal)
        except (AttributeError, IndexError, KeyError, TypeError):
            raise _failed() from None  # an answer in a shape GitHub does not document
        finally:
            self._token = None

    def _open(self, proposal: Proposal) -> str:
        branch = proposal.branch
        main = self._call("GET", f"{REPO}/git/ref/heads/main")["object"]["sha"]
        if main != proposal.base_commit:
            raise Refused("pull-request", "The platform checkout is not at the current main. Update "
                          "it and send the request again, so today's rules judge the claim.")
        if self._call("GET", f"{REPO}/git/ref/heads/{branch}", ok=(200, 404)) is None:
            self._push(proposal, main)
        else:
            self._same_or_refuse(proposal)
        pulls = self._call("GET", f"{REPO}/pulls?state=all&head={OWNER}:{branch}")
        for pull in pulls:
            if pull["state"] == "open":
                return self._address(pull, branch)
        if pulls:
            raise Refused("pull-request", "A pull request for this request was already closed. "
                          "Delete its branch first if it should be proposed again.")
        return self._address(self._call("POST", f"{REPO}/pulls", {
            "title": proposal.title, "body": proposal.body, "head": branch, "base": "main",
            "maintainer_can_modify": False}), branch)

    @staticmethod
    def _address(pull: dict, branch: str) -> str:
        """Only a pull request from this branch into main counts as opened."""
        if pull["base"]["ref"] != "main" or pull["head"]["ref"] != branch \
                or not PULL_URL.fullmatch(pull["html_url"]):
            raise _failed()
        return pull["html_url"]

    def _push(self, p: Proposal, main: str) -> None:
        base = self._call("GET", f"{REPO}/git/commits/{main}")["tree"]["sha"]
        tree = self._call("POST", f"{REPO}/git/trees", {"base_tree": base, "tree": [
            {"path": path, "mode": "100644", "type": "blob", "content": text}
            for path, text in sorted(p.files.items())]})["sha"]
        commit = self._call("POST", f"{REPO}/git/commits", {
            "message": p.title, "tree": tree, "parents": [main]})["sha"]
        # Creating a ref fails when it exists, so this can never move a branch.
        self._call("POST", f"{REPO}/git/refs", {"ref": f"refs/heads/{p.branch}", "sha": commit})

    def _same_or_refuse(self, p: Proposal) -> None:
        """A retry finds its own branch. Anyone else's content is left alone."""
        compared = self._call("GET", f"{REPO}/compare/main...{p.branch}")
        same = {f["filename"] for f in compared["files"]} == set(p.files) and all(
            self._call("GET", f"{REPO}/contents/{path}?ref={p.branch}", ok=(200, 404), raw=True)
            == text for path, text in p.files.items())
        if not same:
            raise Refused("pull-request", "A different request for this name is already open. Finish "
                          "or close that one first.")
