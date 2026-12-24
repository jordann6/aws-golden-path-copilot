"""Signs in to GitHub as the platform copilot's own App.

The private key signs a short proof, which GitHub exchanges for a one hour
token. That token is limited to idp-platform and to contents and pull requests.
It is kept in memory only, and a reply that grants anything else is refused.
"""
from __future__ import annotations

import os
import re
import stat
import time
from typing import Callable

import jwt

from .claim import PLATFORM_REPO
from .outcome import Refused
from .safe import Secret, read_json

PERMISSIONS = {"contents": "write", "pull_requests": "write"}
MAX_KEY = 16 * 1024
Send = Callable[..., tuple[int, bytes]]


def _refuse(why: str) -> Refused:
    return Refused("github-app", f"The copilot's GitHub App could not be used. {why}")


def read_key(path: str) -> bytes:
    """Reads the key only if it is a plain file that nobody else can open."""
    wrong = _refuse("The private key must be your own regular file with mode 600.")
    try:
        # NONBLOCK keeps a named pipe from hanging the open.
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, ValueError):
        raise wrong from None
    try:
        facts = os.fstat(handle)
        if not stat.S_ISREG(facts.st_mode) or stat.S_IMODE(facts.st_mode) != 0o600 \
                or facts.st_uid != os.geteuid() or facts.st_size > MAX_KEY:
            raise wrong
        return os.read(handle, MAX_KEY)
    finally:
        os.close(handle)


class AppCredentials:
    """Checks the settings at once, and asks for a token only when called."""

    def __init__(self, app_id: str, key_path: str):
        if not re.fullmatch(r"[0-9]{1,12}", app_id or "") or not key_path:
            raise _refuse("Set IDP_GITHUB_APP_ID and IDP_GITHUB_APP_KEY.")
        self._app_id, self._key_path = app_id, key_path
        self._proof()

    def _proof(self) -> Secret:
        now = int(time.time())
        claims = {"iat": now - 60, "exp": now + 540, "iss": self._app_id}
        key = read_key(self._key_path)
        try:
            return Secret(jwt.encode(claims, key, algorithm="RS256"))
        except Exception:  # whatever the library says could describe the key
            raise _refuse("The private key is not usable.") from None

    def token(self, send: Send) -> Secret:
        proof = self._proof()
        found = self._ask(send, "GET", f"/repos/{PLATFORM_REPO}/installation", proof, None, 200)
        number = found.get("id")
        if type(number) is not int:
            raise _refuse("GitHub's answer was not understood.")
        granted = self._ask(send, "POST", f"/app/installations/{number}/access_tokens", proof,
                            {"repositories": [PLATFORM_REPO.split("/")[1]], "permissions": PERMISSIONS},
                            201)
        repositories, permissions = granted.get("repositories"), granted.get("permissions")
        names = [r.get("full_name") if isinstance(r, dict) else None for r in repositories] \
            if isinstance(repositories, list) else []
        # GitHub adds read access to metadata to every token.
        if names != [PLATFORM_REPO] or not isinstance(permissions, dict) \
                or {k: v for k, v in permissions.items() if (k, v) != ("metadata", "read")} != PERMISSIONS:
            raise _refuse("GitHub granted something other than the two permissions on idp-platform.")
        token = granted.get("token")
        if not isinstance(token, str) or not token.startswith("ghs_"):
            raise _refuse("GitHub did not return an App token.")
        try:
            return Secret(token)
        except ValueError:
            raise _refuse("GitHub did not return an App token.") from None

    @staticmethod
    def _ask(send: Send, method: str, path: str, proof: Secret, body: dict | None, ok: int) -> dict:
        try:
            code, reply = send(method, path, proof, body, "application/vnd.github+json")
            answer = read_json(reply) if code == ok else None
        except (OSError, ValueError):
            answer = None
        if not isinstance(answer, dict):
            raise _refuse("GitHub did not accept it, or it is not installed on idp-platform.")
        return answer
