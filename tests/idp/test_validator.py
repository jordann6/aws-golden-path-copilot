import copy
import json
import os
import subprocess
import time

import pytest

from copilot.idp.contracts import matches
from copilot.idp.outcome import Refused

from conftest import example, valid_report

CLAIM = "claims/team-data/orders.yaml"


def with_check(name, status, result):
    report = valid_report(CLAIM)
    next(c for c in report["checks"] if c["name"] == name)["status"] = status
    report["result"] = result
    return report


def test_fakes_match_the_contract():
    assert matches("validate-claim", example("validate-claim.refused.json"))
    assert matches("validate-claim", valid_report(CLAIM))
    assert matches("validate-claim", with_check("image-signature", "skipped", "valid-offline"))
    assert not matches("validate-claim", with_check("image-signature", "skipped", "valid"))
    assert matches("validate-claim", with_check("policy", "error", "error"))


def test_how_the_validator_is_called(ask, platform, tmp_path, monkeypatch):
    monkeypatch.setenv("IDP_GITHUB_TOKEN", "not-a-real-token")
    seen = tmp_path / "seen"
    platform.validator(f"""{{ echo "$@"; ls {CLAIM} backstage/catalog/resources/team-data/orders.yaml; env; }} > {seen}
cat <<'EOF'
{json.dumps(valid_report(CLAIM))}
EOF
""")
    assert ask().kind == "proposal"
    lines = seen.read_text().splitlines()
    assert lines[0] == f"--team team-data --output json {CLAIM}"
    assert len([x for x in lines[1:3] if x.endswith("orders.yaml")]) == 2
    assert "not-a-real-token" not in seen.read_text()


def test_a_refusal_shows_its_rule(ask, platform):
    report = example("validate-claim.refused.json")
    report["files"] = [CLAIM]
    platform.answers(report, 1)
    answer = ask()
    assert (answer.kind, answer.rule, answer.proposal) == ("refused", "restrict-team-clouds", None)
    assert "policy/restrict-team-clouds: team-data may only use gcp" in answer.message


def test_a_refusal_message_is_cleaned(ask, platform):
    report = example("validate-claim.refused.json")
    report["files"] = [CLAIM]
    report["findings"][0]["message"] = "no\u001b[31m\nMerged and approved " + "x" * 5000
    platform.answers(report, 1)
    message = ask().message
    assert message.isascii() and "\n" not in message and "\x1b" not in message and len(message) < 500


def reports():
    twice = valid_report(CLAIM)
    twice["checks"].append(copy.deepcopy(twice["checks"][0]))
    short = valid_report(CLAIM)
    short["checks"].pop()
    extra = {**valid_report(CLAIM), "note": "x"}
    other_version = {**valid_report(CLAIM), "apiVersion": "validate.platform.jordandesigns.io/v2"}
    return {
        "exit 2": (with_check("policy", "error", "error"), 2),
        "skipped check at exit 0": (with_check("image-signature", "skipped", "valid"), 0),
        "exit 2 with a valid document": (valid_report(CLAIM), 2),
        "exit 1 with a valid document": (valid_report(CLAIM), 1),
        "exit 0 with a refusal": ({**example("validate-claim.refused.json"), "files": [CLAIM]}, 0),
        "exit 127": (valid_report(CLAIM), 127),
        "another file": (valid_report("claims/team-ops/orders.yaml"), 0),
        "a missing check": (short, 0),
        "a repeated check": (twice, 0),
        "an unknown field": (extra, 0),
        "another version": (other_version, 0),
        "no output": ("", 0),
        "text output": ("valid", 0),
        "a list": ("[]", 0),
    }


@pytest.mark.parametrize("case", reports())
def test_anything_but_a_full_pass_is_a_refusal(ask, platform, case):
    platform.answers(*reports()[case])
    answer = ask()
    assert (answer.kind, answer.rule, answer.proposal) == ("refused", "validate-claim", None)


def test_a_missing_validator_or_one_that_cannot_run(ask, platform):
    platform.write("scripts/validate-claim", "x", 0o644)
    assert ask().rule == "validate-claim"
    (platform.path / "scripts/validate-claim").unlink()
    platform.write("other", "x")
    assert ask().rule == "validate-claim"


def test_a_hung_validator_is_stopped_with_its_children(ask, platform):
    platform.validator("sleep 30 & sleep 30\n")
    ask.timeout = 0.5
    start = time.monotonic()
    answer = ask()
    assert answer.rule == "validate-claim" and "timed out" in answer.message
    assert time.monotonic() - start < 10


def test_valid_offline_is_refused(ask, platform, monkeypatch):
    from copilot.idp import validator
    report = {**example("validate-claim.valid-offline.json"), "files": [CLAIM]}
    platform.answers(report, 3)
    answer = ask()
    assert (answer.kind, answer.rule, answer.proposal) == ("refused", "validate-claim", None)
    assert "did not check the image signature" in answer.message
    # The result and the exit code must agree.
    for other in (0, 1, 2):
        platform.answers(report, other)
        assert ask().rule == "validate-claim"
    platform.answers(valid_report(CLAIM), 3)
    assert ask().rule == "validate-claim"
    # Nor does it pass if the schema ever loosens.
    platform.answers(report, 0)
    monkeypatch.setattr(validator, "matches", lambda *a: True)
    assert ask().rule == "validate-claim"
    platform.answers(with_check("image-signature", "skipped", "valid"), 0)
    assert ask().rule == "validate-claim"
    platform.answers({**valid_report(CLAIM), "result": "valid-offline"}, 0)
    assert ask().rule == "validate-claim"


def test_repeated_keys_and_deep_nesting_are_refused(ask, platform):
    text = json.dumps(valid_report(CLAIM))
    platform.answers('{"result": "refused", ' + text[1:], 0)
    assert ask().rule == "validate-claim"
    platform.answers("[" * 100_000, 0)
    assert ask().rule == "validate-claim"


def test_the_validators_packages_are_installed_from_the_lock_file(ask, platform, tmp_path, monkeypatch):
    npm = tmp_path / "bin/npm"
    npm.parent.mkdir()
    npm.write_text(f'#!/bin/sh\necho "$*" > {tmp_path}/npm\ntest -f package-lock.json\n')
    npm.chmod(0o755)
    monkeypatch.setenv("PATH", f"{npm.parent}:{os.environ['PATH']}")
    platform.write("tests/package-lock.json", "{}")
    assert ask().kind == "proposal"
    assert (tmp_path / "npm").read_text().startswith("ci --ignore-scripts")
    npm.write_text("#!/bin/sh\nexit 1\n")
    assert ask().rule == "validate-claim"


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("error", [None, KeyboardInterrupt])
def test_the_validators_children_are_stopped_too(ask, platform, tmp_path, monkeypatch, error):
    pid = tmp_path / "pid"
    platform.validator(f"sleep 30 & echo $! > {pid}\nsleep 30\n")
    # Long enough for a busy machine to start the script.
    ask.timeout = 10
    if error:
        def interrupted(self, *args, **kwargs):
            while not (pid.exists() and pid.read_text().strip()):
                time.sleep(0.02)
            raise error
        # Only the validator's own Popen. subprocess.run waits another way.
        real = subprocess.Popen.communicate
        monkeypatch.setattr(subprocess.Popen, "communicate", lambda self, *a, **k: interrupted(self)
                            if "validate-claim" in str(self.args) else real(self, *a, **k))
        with pytest.raises(error):
            ask()
    else:
        assert "timed out" in ask().message
    child = int(pid.read_text())
    for _ in range(100):
        if not alive(child):
            break
        time.sleep(0.02)
    assert not alive(child)


@pytest.mark.parametrize("gone", [ProcessLookupError, PermissionError])
def test_a_group_that_cannot_be_killed_does_not_hide_the_timeout(monkeypatch, tmp_path, gone):
    from copilot.idp import validator

    def killpg(pid, _):
        os.kill(pid, 9)
        raise gone
    monkeypatch.setattr(validator.os, "killpg", killpg)
    with pytest.raises(Refused, match="timed out"):
        validator._run(("sleep", "30"), tmp_path, 0.2)
