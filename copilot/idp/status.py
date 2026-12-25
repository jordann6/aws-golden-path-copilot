"""The only module that knows the status API.

Contract: contracts/README.md in idp-platform (ADR-0030). The answer is data.
It is checked against the schema and the request, put into fixed sentences here,
and never sent to the model.
"""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.client import HTTPException

from .contracts import matches
from .outcome import Refused
from .safe import Secret, read_json

STALE_AFTER = timedelta(minutes=5)
MAX_BYTES = 256 * 1024
ERRORS = {
    401: "The status service did not accept your sign-in.",
    403: "The status service says that service is not your team's.",
    404: "Your team has no service with that name.",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # A redirect would carry the token to another address.
    def redirect_request(self, *args, **kwargs):
        return None


def http_get(url: str, token: Secret) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"Authorization": token.header(),
                                                   "Accept": "application/json"})
    # Plain http is only for this machine, so it never goes through a proxy.
    handlers = [urllib.request.ProxyHandler({})] if urllib.parse.urlsplit(url).scheme == "http" else []
    try:
        with urllib.request.build_opener(NoRedirect, *handlers).open(request, timeout=15) as reply:  # nosec B310
            body = reply.read(MAX_BYTES + 1)
            if reply.length:
                raise OSError("the reply was too large or cut off")
            return reply.status, body
    except urllib.error.HTTPError as e:
        return e.code, b""


class StatusClient:
    def __init__(self, base_url: str, token: str, get=http_get):
        try:
            url = urllib.parse.urlsplit(base_url)
            local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
            plain = re.fullmatch(r"[A-Za-z0-9.:/_-]+", base_url)
            if not plain or not (local or (url.scheme == "https" and url.hostname)):
                raise ValueError
            self._token = Secret(token)
        except ValueError:
            raise Refused("status", "The status service is not configured correctly, so the state "
                          "is unknown.") from None
        self._base, self._get = base_url.rstrip("/"), get

    def service(self, team: str, cloud: str, name: str) -> dict:
        unreadable = Refused("status", "The status service gave no usable answer, so the state is "
                             "unknown.")
        try:
            code, body = self._get(f"{self._base}/v1/teams/{team}/services/{name}", self._token)
        except (OSError, HTTPException, ValueError):
            raise unreadable from None
        if code in ERRORS:
            raise Refused("status", ERRORS[code])
        if code != 200 or len(body) > MAX_BYTES:
            raise unreadable
        try:
            answer = read_json(body)
        except ValueError:
            raise unreadable from None
        if not matches("status-service", answer) \
                or (answer["team"], answer["cloud"], answer["name"]) != (team, cloud, name):
            raise unreadable
        return answer


def _time(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _is_current(value: str | None, now: datetime) -> bool:
    at = _time(value)
    return at is not None and abs(now - at) <= STALE_AFTER


def _release(status: dict, now: datetime) -> str:
    name, r = status["name"], status["release"]
    if not _is_current(status["generatedAt"], now):
        return f"The answer about {name} is stale, so its current release state is unknown."
    if r["state"] == "released" and r["confirmation"] == "ready":
        if r["requestedDigest"] is None or r["requestedDigest"] != r["runningDigest"]:
            return (f"The release state of {name} is unknown. The service reported released, but the "
                    "running image is not the requested one.")
        return f"{name} is released. The cloud confirmed the new revision is ready."
    if r["state"] == "failed":
        return f"The last release of {name} failed."
    if r["state"] == "rolling-out" and r["confirmation"] == "accepted":
        return (f"{name} is not released yet. The cloud accepted the change but has not confirmed "
                "that the new revision is ready.")
    if r["state"] == "rolling-out":
        return f"{name} is still rolling out and is not released yet."
    return f"The release state of {name} is unknown."


def _signal(label: str, s: dict, now: datetime) -> str:
    state = s["state"]
    if s["observedAt"] is None and state not in ("unknown", "stale"):
        # The platform's way to say that the source gives no time.
        return f"{label}: {state} (time not known)"
    if state not in ("unknown", "stale") and not _is_current(s["observedAt"], now):
        state = "stale"
    note = {"unknown": " (could not be read)", "stale": " (too old to rely on)"}.get(state, "")
    return f"{label}: {state}{note}"


def describe(status: dict, now: datetime | None = None) -> str:
    """Fixed sentences around checked values. The service's own text (reasons,
    messages, links) is never shown, because it could say anything."""
    now = now or datetime.now(timezone.utc)
    release = status["release"]
    lines = [_release(status, now),
             f"Environment: {status['environment']}, cloud: {status['cloud']}",
             f"Requested image: {release['requestedDigest'] or 'unknown'}",
             f"Running image: {release['runningDigest'] or 'unknown'}"]
    lines += [_signal(label, status["signals"][key], now) for key, label in
              (("gitops", "GitOps"), ("infrastructure", "Infrastructure"), ("health", "Health"),
               ("database", "Database")) if key in status["signals"]]
    if release["state"] == "failed":
        lines.append("The reason is in the service's status on the platform.")
    return "\n".join(lines)
