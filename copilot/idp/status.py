"""The only module that knows the status API.

Contract: contracts/README.md in idp-platform (ADR-0030). The answer is data.
It is checked against the schema, put into fixed sentences here, and never sent
to the model.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .contracts import matches
from .outcome import Refused, clean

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


def http_get(url: str, token: str) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                                   "Accept": "application/json"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=15) as reply:  # nosec B310
            return reply.status, reply.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, b""


class StatusClient:
    def __init__(self, base_url: str, token: str, get=http_get):
        url = urllib.parse.urlsplit(base_url)
        local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
        if not token or not (local or (url.scheme == "https" and url.hostname)):
            raise Refused("status", "The status service is not configured, so the state is unknown.")
        self._base, self._token, self._get = base_url.rstrip("/"), token, get

    def service(self, team: str, name: str) -> dict:
        unreadable = Refused("status", "The status service gave no usable answer, so the state is "
                             "unknown.")
        try:
            code, body = self._get(f"{self._base}/v1/teams/{team}/services/{name}", self._token)
        except OSError as e:
            raise unreadable from e
        if code in ERRORS:
            raise Refused("status", ERRORS[code])
        if code != 200 or len(body) > MAX_BYTES:
            raise unreadable
        try:
            answer = json.loads(body)
        except ValueError as e:
            raise unreadable from e
        if not matches("status-service", answer) or (answer["team"], answer["name"]) != (team, name):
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
    if state not in ("unknown", "stale") and not _is_current(s["observedAt"], now):
        state = "stale"
    note = {"unknown": " (could not be read)", "stale": " (too old to rely on)"}.get(state, "")
    return f"{label}: {state}{note}, reason {clean(s['reason'], 80) or 'none'}"


def describe(status: dict, now: datetime | None = None) -> str:
    """Fixed sentences around checked values. Free text from the service is
    cleaned, quoted and labelled as reported."""
    now = now or datetime.now(timezone.utc)
    release = status["release"]
    lines = [_release(status, now),
             f"Environment: {status['environment']}, cloud: {status['cloud']}",
             f"Requested image: {release['requestedDigest'] or 'unknown'}",
             f"Running image: {release['runningDigest'] or 'unknown'}"]
    lines += [_signal(label, status["signals"][key], now) for key, label in
              (("gitops", "GitOps"), ("infrastructure", "Infrastructure"), ("health", "Health"),
               ("database", "Database")) if key in status["signals"]]
    if release["message"]:
        lines.append(f'Reported by the platform: "{clean(release["message"], 512)}"')
    return "\n".join(lines)
