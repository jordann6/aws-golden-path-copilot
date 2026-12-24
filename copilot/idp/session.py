"""Who is asking. The team comes from here and from nowhere else.

A Session is built by sign-in code, never from request text or model output.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

import yaml

from .. import config
from .outcome import Refused
from .platform import Platform
from .safe import child_env

SETTINGS_FILE = config.DATA_DIR / "idp.yaml"
OWNER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
COST_CENTER = re.compile(r"cc-[0-9]{4}")


@dataclass(frozen=True)
class Session:
    team: str
    user: str
    cost_center: str


def settings() -> dict:
    return yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8"))


def require(session: Session | None, platform: Platform) -> str:
    """Checks the session and returns the team's cloud. Fails closed."""
    if not isinstance(session, Session) or not isinstance(session.team, str) or not session.team:
        raise Refused("no-team", "You are not signed in with a team, so nothing can be requested.")
    cloud = platform.team_clouds().get(session.team)
    if cloud is None:
        raise Refused("no-team", "Your team has no cloud in the platform catalog, so nothing can "
                      "be requested.")
    if not (isinstance(session.user, str) and OWNER.fullmatch(session.user)
            and isinstance(session.cost_center, str) and COST_CENTER.fullmatch(session.cost_center)):
        raise Refused("no-team", "Your sign-in has no usable owner or cost center.")
    return cloud


def github_login() -> str:
    """The signed-in GitHub user, as github.com reports it for gh's own login.
    Tokens and GH_HOST in the environment are not passed on."""
    env = child_env("XDG_CONFIG_HOME", "GH_CONFIG_DIR", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
    try:
        done = subprocess.run(["gh", "api", "--hostname", "github.com", "user", "--jq", ".login"],
                              check=True, capture_output=True, text=True, timeout=30, env=env)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refused("no-team", "GitHub sign-in could not be verified (gh auth login).") from None
    return done.stdout.strip()


def from_github(platform: Platform, team: str | None = None, login=github_login) -> Session:
    """The same sign-in rule as Backstage (ADR-0019 in idp-platform). `team`
    only chooses between teams the catalog already says this person is in."""
    person = platform.person(login() or "")
    if person is None:
        raise Refused("no-team", "Your GitHub user is not in the platform catalog.")
    name, member_of = person
    teams = sorted(set(member_of) & set(platform.team_clouds()))
    if team is None and len(teams) == 1:
        team = teams[0]
    if team is None:
        raise Refused("no-team", "You are in more than one team. Choose one with --team.")
    if team not in teams:
        raise Refused("no-team", "You are not a member of that team.")
    return Session(team=team, user=name, cost_center=settings()["cost_centers"].get(team, ""))
