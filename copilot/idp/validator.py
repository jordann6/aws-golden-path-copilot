"""The only module that knows how scripts/validate-claim is called.

Contract: contracts/README.md in idp-platform (ADR-0030). One result lets a
claim through, which is exit 0, result valid and every named check passed.
Everything else is a refusal, including valid-offline and any output this
module does not recognize.

The validator runs from a fresh copy of the platform's commit, never from the
checkout's own files.
"""
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .contracts import matches
from .outcome import Refused, clean
from .platform import Platform
from .safe import child_env, read_json

CHECKS = ("parse", "schema", "context", "pairing", "policy", "image-signature")
RESULTS = {0: "valid", 1: "refused", 2: "error", 3: "valid-offline"}
TIMEOUT_SECONDS = 300
MAX_OUTPUT = 1024 * 1024
# The lock file in the same commit pins every package by its hash.
INSTALL = ("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline")


@dataclass(frozen=True)
class Report:
    checks: tuple[str, ...]


def _not_judged(why: str) -> Refused:
    return Refused("validate-claim", f"The claim could not be fully checked ({why}), so it is "
                   "refused. This is not a judgement about the request.")


def _run(command: tuple[str, ...], folder: Path, timeout: float) -> tuple[int, bytes]:
    try:
        process = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL,
                                   env=child_env("DOCKER_HOST", "CROSSPLANE_SCHEMA_CACHE"),
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
    except OSError:
        raise _not_judged(f"{Path(command[0]).name} could not be started") from None
    try:
        out, _ = process.communicate(timeout=timeout)
    except BaseException as e:
        # The tools it started hold the pipe open, so the whole group goes. Also
        # on Ctrl-C, which does not reach a group of its own.
        # The group can be gone already, or on macOS hold nothing we may signal.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        if isinstance(e, subprocess.TimeoutExpired):
            raise _not_judged(f"{Path(command[0]).name} timed out") from None
        raise
    return process.returncode, out


def validate(platform: Platform, team: str, files: dict[str, str], claim: str,
             timeout: float = TIMEOUT_SECONDS) -> Report:
    """Judges one claim. `files` holds it and its catalog entity."""
    if not platform.has("scripts/validate-claim"):
        raise _not_judged("the platform commit has no validator")
    with tempfile.TemporaryDirectory(prefix="idp-claim-") as folder:
        rules, tree = Path(folder).resolve() / "platform", Path(folder).resolve() / "request"
        platform.export(rules)
        if platform.has("tests/package-lock.json"):
            code, _ = _run(INSTALL, rules / "tests", timeout)
            if code != 0:
                raise _not_judged("the validator's packages could not be installed")
        for path, content in files.items():
            (tree / path).parent.mkdir(parents=True, exist_ok=True)
            (tree / path).write_text(content, encoding="utf-8")
        code, out = _run((str(rules / "scripts/validate-claim"), "--team", team, "--output", "json",
                          claim), tree, timeout)
    try:
        report = read_json(out) if len(out) <= MAX_OUTPUT else None
    except ValueError:
        raise _not_judged("the validator's output was not readable") from None
    if not matches("validate-claim", report) or report["result"] != RESULTS.get(code) \
            or report["files"] != [claim]:
        raise _not_judged("the validator's output did not match its contract")

    if code == 1:
        reasons = [f"{clean(f['check'], 40)}/{clean(f['rule'], 80)}: {clean(f['message'])}"
                   for f in report["findings"][:10]]
        raise Refused(clean(report["findings"][0]["rule"], 80) if reasons else "validate-claim",
                      "The platform refused the claim. " + " | ".join(reasons or ["No rule given."]))
    if code == 3:
        # This module never asks for an offline run, so it is not a pass here.
        raise _not_judged("the validator ran offline and did not check the image signature")
    states = [(c["name"], c["status"]) for c in report["checks"]]
    missing = [name for name in CHECKS if (name, "pass") not in states]
    if code != 0 or missing or len(states) != len(CHECKS):
        why = f"not passed: {', '.join(missing)}" if missing else "an unexpected set of checks"
        raise _not_judged(why)
    return Report(checks=CHECKS)
