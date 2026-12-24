"""The only module that knows how scripts/validate-claim is called.

Contract: contracts/README.md in idp-platform (ADR-0030). One result lets a
claim through, which is exit 0 with every named check passed. Everything else
is a refusal, including output this module does not recognize.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .contracts import matches
from .outcome import Refused, clean
from .platform import Platform

CHECKS = ("parse", "schema", "context", "pairing", "policy", "image-signature")
RESULTS = {0: "valid", 1: "refused", 2: "error"}
TIMEOUT_SECONDS = 300
# The validator runs other tools. It gets what they need and none of our tokens.
ENVIRONMENT = ("PATH", "HOME", "TMPDIR", "LANG", "DOCKER_HOST", "CROSSPLANE_SCHEMA_CACHE",
               "SSL_CERT_FILE", "HTTPS_PROXY", "NO_PROXY")


@dataclass(frozen=True)
class Report:
    checks: tuple[str, ...]


def _not_judged(why: str) -> Refused:
    return Refused("validate-claim", f"The claim could not be fully checked ({why}), so it is "
                   "refused. This is not a judgement about the request.")


def _run(command: list[str], tree: Path, timeout: float) -> tuple[int, str]:
    env = {k: os.environ[k] for k in ENVIRONMENT if k in os.environ}
    try:
        process = subprocess.Popen(command, cwd=tree, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
    except OSError as e:
        raise _not_judged("the validator could not be started") from e
    try:
        out, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as e:
        # The tools it started hold the pipe open, so the whole group goes.
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise _not_judged("the validator timed out") from e
    return process.returncode, out.decode("utf-8", "replace")


def validate(platform: Platform, team: str, tree: Path, claim: str,
             timeout: float = TIMEOUT_SECONDS) -> Report:
    """Judges one claim in `tree`, which also holds its catalog entity."""
    script = platform.path / "scripts" / "validate-claim"
    if not script.is_file():
        raise _not_judged("the validator is missing from the platform checkout")
    code, out = _run([str(script), "--team", team, "--output", "json", claim], tree, timeout)
    try:
        report = json.loads(out)
    except ValueError as e:
        raise _not_judged("the validator's output was not readable") from e
    if not matches("validate-claim", report) or report["result"] != RESULTS.get(code) \
            or report["files"] != [claim]:
        raise _not_judged("the validator's output did not match its contract")

    if code == 1:
        reasons = [f"{clean(f['check'], 40)}/{clean(f['rule'], 80)}: {clean(f['message'])}"
                   for f in report["findings"][:10]]
        raise Refused(clean(report["findings"][0]["rule"], 80) if reasons else "validate-claim",
                      "The platform refused the claim. " + " | ".join(reasons or ["No rule given."]))
    states = [(c["name"], c["status"]) for c in report["checks"]]
    missing = [name for name in CHECKS if (name, "pass") not in states]
    if code != 0 or missing or len(states) != len(CHECKS):
        why = f"not passed: {', '.join(missing)}" if missing else "an unexpected set of checks"
        raise _not_judged(why)
    return Report(checks=CHECKS)
