"""Reads one commit of the platform repository, and never its working files.

The commit is fixed when a Platform is built, before anyone signs in. Teams,
rules and existing claims are then read from git objects, so an edited file, a
hidden change or a checkout that moves meanwhile has no effect. Build a new
Platform for each request.

git does not check an object's hash when it reads one, so an object rewritten
inside .git would pass as the commit's own. Every commit, tree and file is
therefore hashed here, from the commit down.

Teams, clouds and people come from the same catalog files Backstage reads
(ADR-0012, ADR-0019 in idp-platform), so the copilot keeps no list of its own.
"""
from __future__ import annotations

import hashlib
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
FILE, PROGRAM, FOLDER = "100644", "100755", "40000"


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
        root = re.match(rb"tree ([a-f0-9]{40})\n", self._objects([self.commit], "commit")[0])
        if not root:
            raise self._unreadable()
        self._files: dict[str, tuple[str, str]] = {}
        folders = [("", root[1].decode())]
        while folders:
            trees = self._objects([oid for _, oid in folders], "tree")
            deeper = []
            for (folder, _), tree in zip(folders, trees):
                for mode, name, oid in self._entries(tree):
                    path = folder + name
                    if mode == FOLDER:
                        deeper.append((path + "/", oid))
                    else:
                        self._files[path] = (mode, oid)
            folders = deeper

    def _entries(self, tree: bytes) -> list[tuple[str, str, str]]:
        """Mode, name and object of each entry in a raw git tree."""
        entries, at = [], 0
        while at < len(tree):
            end = tree.find(b"\0", at)
            mode, _, name = tree[at:end].partition(b" ")
            oid = tree[end + 1:end + 21]
            if end < 0 or not name or b"/" in name or len(oid) != 20:
                raise self._unreadable()
            entries.append((mode.decode("ascii", "replace"),
                            name.decode("utf-8", "surrogateescape"), oid.hex()))
            at = end + 21
        return entries

    def _objects(self, oids: list[str], kind: str) -> list[bytes]:
        """The objects' content, each one checked against its own hash."""
        out = self._git("cat-file", "--batch", stdin="".join(f"{o}\n" for o in oids).encode())
        found, at = [], 0
        for oid in oids:
            head, _, _ = out[at:at + 200].partition(b"\n")
            facts = head.decode("ascii", "replace").split()
            if len(facts) != 3 or facts[:2] != [oid, kind] or not facts[2].isdigit():
                raise self._unreadable()
            start = at + len(head) + 1
            at = start + int(facts[2]) + 1
            content = out[start:at - 1]
            # Git names an object by this hash. It is not a choice made here.
            named = hashlib.sha1(b"%s %d\0" % (kind.encode(), len(content)), usedforsecurity=False)
            named.update(content)
            if named.hexdigest() != oid:
                raise self._unreadable()
            found.append(content)
        return found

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
            return self._objects([oid], "blob")[0].decode("utf-8")
        except UnicodeDecodeError:
            raise self._unreadable() from None

    def export(self, folder: Path) -> None:
        """Writes the commit's files, byte for byte, into an empty folder."""
        if any(mode not in (FILE, PROGRAM) for mode, _ in self._files.values()):
            raise self._unreadable()
        contents = self._objects([oid for _, oid in self._files.values()], "blob")
        for (name, (mode, _)), content in zip(self._files.items(), contents):
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise self._unreadable()
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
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
