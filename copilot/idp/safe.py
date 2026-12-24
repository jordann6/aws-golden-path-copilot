"""Shared handling of child processes, secrets and JSON from outside."""
from __future__ import annotations

import json
import os
import re

# What the tools we start need. No token is on this list.
_BASE = ("PATH", "HOME", "TMPDIR", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY",
         "https_proxy", "NO_PROXY", "no_proxy")


def child_env(*extra: str) -> dict[str, str]:
    return {k: os.environ[k] for k in (*_BASE, *extra) if k in os.environ}


class Secret:
    """A token that does not show itself when printed, logged or put in a
    traceback. Only characters that fit in a header are accepted."""

    __slots__ = ("_value",)

    def __init__(self, value: object):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,8192}", value):
            raise ValueError("not a usable token")
        self._value = value

    def header(self) -> str:
        return f"Bearer {self._value}"

    def __repr__(self) -> str:
        return "Secret(hidden)"


def read_json(text: str | bytes) -> object:
    """Strict JSON. A repeated key could hide one answer behind another."""
    def once(pairs):
        found = dict(pairs)
        if len(found) != len(pairs):
            raise ValueError("a key appears twice")
        return found

    def constant(name):
        raise ValueError(name)

    try:
        return json.loads(text, object_pairs_hook=once, parse_constant=constant)
    except RecursionError:
        raise ValueError("nested too deeply") from None
