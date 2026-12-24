"""Reads one commit of the platform repository, and never its working files.

The commit is fixed when a Platform is built, before anyone signs in. Teams,
rules and existing claims are then read from git objects, so an edited file, a
hidden change or a checkout that moves meanwhile has no effect. Build a new
Platform for each request.

Teams, clouds and people come from the same catalog files Backstage reads
(ADR-0012, ADR-0019 in idp-platform), so the copilot keeps no list of its own.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath

import yaml

from .outcome import Refused
from .safe import child_env

CLOUD_ANNOTATION = "platform.jordandesigns.io/default-cloud"
CLOUDS = ("aws", "azure", "gcp")
# Repository settings that could start a program, or show other content than
# the commit holds. The commands used below run no hook, filter or fetch.
GIT = ("git", "--no-replace-objects", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
       "-c", "core.sshCommand=false", "-c", "protocol.allow=never")
FILE, PROGRAM = "100644", "100755"


def _map(value: object) -> dict:
    return value if isinstance(value, dict) else {}


class Platform:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.pin()

    def pin(self) -> None:
        self.commit = self._git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        if not re.fullmatch(r"[a-f0-9]{40}", self.commit):
            raise self._unreadable()
        self._files: dict[str, tuple[str, str]] = {}
        for entry in self._git("ls-tree", "-r", "-z", "--full-tree", self.commit).split(b"\0"):
            if entry:
                facts, name = entry.split(b"\t", 1)
                mode, _, oid = facts.decode().split()
                self._files[name.decode("utf-8", "surrogateescape")] = (mode, oid)

    @staticmethod
    def _unreadable() -> Refused:
        return Refused("platform-checkout", "The platform checkout could not be read, so nothing was "
                       "judged.")

    def _git(self, *args: str, stdin: bytes = b"") -> bytes:
        env = child_env()
        # GIT_* from outside is dropped with the rest of the environment. The
        # ceiling keeps git from using a repository above the given folder.
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_NO_LAZY_FETCH="1",
                   GIT_TERMINAL_PROMPT="0", GIT_CEILING_DIRECTORIES=str(self.path.parent))
        try:
            return subprocess.run([*GIT, "-C", str(self.path), *args], check=True, env=env,
                                  input=stdin, capture_output=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            raise self._unreadable() from None

    def has(self, path: str) -> bool:
        return path in self._files

    def read(self, path: str) -> str:
        mode, oid = self._files.get(path, ("", ""))
        if mode not in (FILE, PROGRAM):
            raise self._unreadable()
        try:
            return self._git("cat-file", "blob", oid).decode("utf-8")
        except UnicodeDecodeError:
            raise self._unreadable() from None

    def export(self, folder: Path) -> None:
        """Writes the commit's files, byte for byte, into an empty folder."""
        out = self._git("cat-file", "--batch",
                        stdin="".join(f"{oid}\n" for _, oid in self._files.values()).encode())
        at = 0
        for name, (mode, oid) in self._files.items():
            head, _, _ = out[at:at + 200].partition(b"\n")
            facts = head.decode().split()
            path = PurePosixPath(name)
            if mode not in (FILE, PROGRAM) or facts[:2] != [oid, "blob"] or path.is_absolute() \
                    or ".." in path.parts:
                raise self._unreadable()
            start = at + len(head) + 1
            at = start + int(facts[2]) + 1
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(out[start:at - 1])
            target.chmod(0o755 if mode == PROGRAM else 0o644)

    def _documents(self, path: str) -> list[dict]:
        try:
            return [d for d in yaml.safe_load_all(self.read(path)) if isinstance(d, dict)]
        except (ValueError, RecursionError, yaml.YAMLError):
            raise self._unreadable() from None

    def team_clouds(self) -> dict[str, str]:
        clouds = {}
        for group in self._documents("backstage/catalog/groups.yaml"):
            meta = _map(group.get("metadata"))
            cloud, name = _map(meta.get("annotations")).get(CLOUD_ANNOTATION), meta.get("name")
            if group.get("kind") == "Group" and cloud in CLOUDS and isinstance(name, str):
                clouds[name] = cloud
        return clouds

    def person(self, github_login: str) -> tuple[str, list[str]] | None:
        """Catalog name and teams of a GitHub user, or None when not listed."""
        for user in self._documents("backstage/catalog/users.yaml"):
            meta = _map(user.get("metadata"))
            login = _map(meta.get("annotations")).get("github.com/user-login")
            if user.get("kind") == "User" and login and str(login).lower() == github_login.lower():
                teams = _map(user.get("spec")).get("memberOf")
                return meta.get("name"), [t for t in teams if isinstance(t, str)] \
                    if isinstance(teams, list) else []
        return None

    def claims(self, team: str) -> set[tuple[str, str]]:
        """Kind and name of every claim the team has, whatever its file is called."""
        found = set()
        for path in self._files:
            if path.startswith(f"claims/{team}/") and path.endswith((".yaml", ".yml", ".json")):
                found |= {(str(d.get("kind")), str(_map(d.get("metadata")).get("name")))
                          for d in self._documents(path)}
        return found
