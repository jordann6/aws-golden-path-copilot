"""Reads the platform repository from a local checkout. Never writes to it.

Teams, clouds and people come from the same catalog files Backstage reads
(ADR-0012, ADR-0019), so the copilot keeps no list of its own.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from .outcome import Refused

CLOUD_ANNOTATION = "platform.jordandesigns.io/default-cloud"
CLOUDS = ("aws", "azure", "gcp")


class Platform:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()

    def _git(self, *args: str) -> str:
        try:
            done = subprocess.run(["git", "-C", str(self.path), *args], check=True,
                                  capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            raise Refused("platform-checkout", "The platform checkout could not be read, so "
                          "nothing was judged.") from e
        return done.stdout.strip()

    def commit(self) -> str:
        """The commit every rule is read from. A checkout with local changes is
        refused, because its rules are not the reviewed ones."""
        if self._git("status", "--porcelain"):
            raise Refused("platform-checkout", "The platform checkout has local changes, so its "
                          "rules are not the reviewed ones. Use a clean checkout of main.")
        return self._git("rev-parse", "HEAD")

    def _catalog(self, name: str) -> list[dict]:
        try:
            text = (self.path / "backstage/catalog" / name).read_text(encoding="utf-8")
            return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
        except (OSError, ValueError, yaml.YAMLError) as e:
            raise Refused("platform-checkout", f"The platform catalog file {name} could not be "
                          "read.") from e

    def team_clouds(self) -> dict[str, str]:
        clouds = {}
        for group in self._catalog("groups.yaml"):
            meta = group.get("metadata", {})
            cloud = (meta.get("annotations") or {}).get(CLOUD_ANNOTATION)
            if group.get("kind") == "Group" and cloud in CLOUDS:
                clouds[meta["name"]] = cloud
        return clouds

    def person(self, github_login: str) -> tuple[str, list[str]] | None:
        """Catalog name and teams of a GitHub user, or None when not listed."""
        for user in self._catalog("users.yaml"):
            meta = user.get("metadata", {})
            login = (meta.get("annotations") or {}).get("github.com/user-login", "")
            if user.get("kind") == "User" and login and login.lower() == github_login.lower():
                return meta["name"], list(user.get("spec", {}).get("memberOf") or [])
        return None

    def has(self, relative: str) -> bool:
        return (self.path / relative).exists()
