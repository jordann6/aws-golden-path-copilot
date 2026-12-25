"""Ask for a claim pull request on the platform, or for a service's status.

    python -m copilot.idp "a small database called orders" --team team-data

Without --open-pr the files and the pull request text are written under out/idp.
"""
from __future__ import annotations

import argparse
import os
import sys

from .. import config
from ..bedrock_client import get_client
from .adapter import Adapter, Answer, submit
from .github_app import AppCredentials
from .outcome import Refused
from .platform import Platform
from .pull_request import DryRun, GitHubPullRequest
from .session import from_github
from .status import StatusClient

EXIT = {"proposal": 0, "status": 0, "refused": 1, "question": 3}


def _finish(answer: Answer) -> int:
    print(f"Refused ({answer.rule}). {answer.message}" if answer.kind == "refused" else answer.message)
    return EXIT[answer.kind]


def _github() -> GitHubPullRequest:
    if os.environ.get("IDP_GITHUB_TOKEN"):
        raise Refused("github-app", "IDP_GITHUB_TOKEN is set. A ready-made token is refused, because it "
                      "could carry a person's rights. Unset it and use the copilot's GitHub App.")
    if not sys.stdin.isatty():
        raise Refused("pull-request", "--open-pr needs a person at a terminal to confirm.")
    return GitHubPullRequest(AppCredentials(os.environ.get("IDP_GITHUB_APP_ID", ""),
                                            os.environ.get("IDP_GITHUB_APP_KEY", "")))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="copilot.idp", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("request")
    p.add_argument("--team", help="which of your own teams this is for, when you are in several")
    p.add_argument("--platform-dir", default=os.environ.get("IDP_PLATFORM_DIR"),
                   help="idp-platform checkout whose HEAD is main (default: IDP_PLATFORM_DIR)")
    p.add_argument("--open-pr", action="store_true",
                   help="offer to open a real pull request as the copilot's GitHub App")
    args = p.parse_args(argv)
    if not args.platform_dir:
        p.error("--platform-dir or IDP_PLATFORM_DIR is required")

    try:
        platform = Platform(args.platform_dir)
        opener = _github() if args.open_pr else DryRun(config.OUT_DIR / "idp")
        session = from_github(platform, args.team)
        url = os.environ.get("IDP_STATUS_URL")
        status = StatusClient(url, os.environ.get("IDP_STATUS_TOKEN", "")) if url else None
        client = get_client()
    except (Refused, RuntimeError) as e:
        print(f"Refused. {e}")
        return EXIT["refused"]

    answer = Adapter(platform, client, status).ask(args.request, session)
    code = _finish(answer)
    if answer.proposal is None:
        return code
    if args.open_pr:
        try:
            agreed = input(f"\nOpen this pull request? Type {answer.confirm}: "
                           ).strip().lower() == answer.confirm
        except EOFError:
            agreed = False
        if not agreed:
            print("Nothing was opened.")
            return 0
    done = submit(answer, opener)
    if done.kind == "refused":
        return _finish(done)
    print(f"\n{'Pull request' if args.open_pr else 'Dry run, written to'}: {done.message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
