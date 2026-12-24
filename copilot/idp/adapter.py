"""The whole path from request text to an answer, in order.

    sign-in, text checks, model, field checks, platform state, render,
    validate-claim, cost, preview, and only then a pull request
"""
from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import ADAPTER_VERSION, model, pricing
from .claim import KINDS, health_path, paths, render
from .outcome import Question, Refused
from .platform import Platform
from .pull_request import Proposal, PullRequests, digest
from .request import Request, check, check_text, read_text
from .session import Session, require, settings
from .status import StatusClient, describe
from .validator import TIMEOUT_SECONDS, Report, validate

APPROVAL_NOTE = ("Text about an approval has no effect here. A reviewer approves the pull request "
                 "on GitHub.")


@dataclass(frozen=True)
class Answer:
    kind: str  # proposal, status, question or refused
    message: str
    rule: str | None = None
    proposal: Proposal | None = None


class Adapter:
    def __init__(self, platform: Platform, client, status: StatusClient | None = None,
                 validator_timeout: float = TIMEOUT_SECONDS):
        self.platform, self.client, self.status = platform, client, status
        self.validator_timeout = validator_timeout

    def ask(self, text: str, session: Session | None) -> Answer:
        """Answers one request. Opens nothing."""
        try:
            return self._ask(text, session)
        except Refused as e:
            return Answer("refused", e.message, e.rule)
        except Question as e:
            return Answer("question", e.message, e.rule)

    def _ask(self, text: str, session: Session | None) -> Answer:
        cloud = require(session, self.platform)
        text = read_text(text)
        check_text(text, session.team, list(self.platform.team_clouds()))
        request = check(model.propose(self.client, text), text, session.team,
                        settings()["image_registry"])
        if request.action == "status":
            if self.status is None:
                raise Refused("status", "The status service is not configured, so the state is "
                              "unknown.")
            return Answer("status", describe(self.status.service(session.team, request.name)))
        return self._propose(request, session, cloud, bool(re.search(r"\bapprov", text.lower())))

    def _propose(self, request: Request, session: Session, cloud: str, approval: bool) -> Answer:
        base = self.platform.commit()
        claim, entity = paths(session.team, request.capability, request.name)
        if self.platform.has(claim) or self.platform.has(entity):
            raise Refused("already-exists", f"Your team already has a {request.capability} named "
                          f"{request.name}. This adapter does not change existing resources.")
        if request.database and not self.platform.has(paths(session.team, "database", request.database)[0]):
            raise Question("database", f"Your team has no database named {request.database} on main. "
                           "Which existing database should the service use?")
        files = render(request, session, cloud)
        with tempfile.TemporaryDirectory(prefix="idp-claim-") as folder:
            tree = Path(folder)
            for path, content in files.items():
                (tree / path).parent.mkdir(parents=True, exist_ok=True)
                (tree / path).write_text(content, encoding="utf-8")
            report = validate(self.platform, session.team, tree, claim, self.validator_timeout)
        if self.platform.commit() != base:
            raise Refused("platform-checkout", "The platform checkout changed during the check. Send "
                          "the request again.")
        cost = pricing.estimate(cloud, request.capability, request.size).text()
        proposal = Proposal(
            team=session.team, capability=request.capability, name=request.name, files=files,
            title=f"{KINDS[request.capability]} {request.name} for {session.team}",
            body=_body(request, session, cloud, cost, report, base), base_commit=base,
            validated=digest(files))
        message = f"{proposal.title}\n\n{proposal.body}"
        return Answer("proposal", f"{message}\n\n{APPROVAL_NOTE}" if approval else message,
                      proposal=proposal)


def submit(answer: Answer, pull_requests: PullRequests) -> Answer:
    """Hands a proposal over. The caller has already shown it, cost included."""
    if answer.proposal is None:
        return answer
    try:
        return Answer("proposal", pull_requests.open(answer.proposal), proposal=answer.proposal)
    except Refused as e:
        return Answer("refused", e.message, e.rule)


def _body(r: Request, s: Session, cloud: str, cost: str, report: Report, base: str) -> str:
    """Built only from checked values. The request text is never quoted."""
    facts = [("Team", s.team), ("Requested by", s.user), ("Cloud", f"{cloud} (from the team)"),
             ("Size", r.size), ("Environment", r.environment), ("Cost center", s.cost_center)]
    if r.capability == "database":
        facts.append(("Deletion policy", "Retain, so the database and its cost stay until someone "
                      "deletes it in the cloud"))
    else:
        facts += [("Image", r.image), ("Visibility", r.visibility), ("Database", r.database or "none"),
                  ("Health path", health_path(r)), ("Port", "8080"), ("Maximum instances", "1")]
    return "\n".join([
        f"Requested through the platform copilot (IDP adapter {ADAPTER_VERSION}).", "",
        *[f"- {k}: {v}" for k, v in facts], "",
        cost, "",
        f"scripts/validate-claim passed every check ({', '.join(report.checks)}) at platform commit "
        f"{base[:12]}. CI runs it again.", "",
        "Merging this pull request lets Argo CD create the resource and adds it to the catalog. "
        "Closing it creates nothing. It needs a reviewer's approval on GitHub."])
