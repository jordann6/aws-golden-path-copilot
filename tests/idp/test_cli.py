import io

import pytest

from copilot import config
from copilot.idp import __main__ as cli
from copilot.idp import session

from conftest import FakeModel, fields


@pytest.fixture
def run(platform, tmp_path, monkeypatch):
    for name in ("IDP_GITHUB_TOKEN", "IDP_GITHUB_APP_ID", "IDP_GITHUB_APP_KEY", "IDP_STATUS_URL", "IDP_STATUS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(cli, "get_client", lambda: FakeModel(fields()))
    monkeypatch.setattr(cli, "from_github",
                        lambda p, team: session.from_github(p, team, login=lambda: "dev1"))
    return lambda *args: cli.main(["a database called orders", "--platform-dir", str(platform.path), *args])


def test_the_default_is_a_dry_run_with_the_cost_shown_first(run, capsys, tmp_path):
    assert run() == 0
    out = capsys.readouterr().out
    assert out.index("Estimated cost") < out.index("Dry run, written to")
    assert (tmp_path / "out/idp/claim-team-data-orders/PULL_REQUEST.md").exists()


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)


def test_open_pr_without_the_app_stops_early(run, capsys, terminal):
    assert run("--open-pr") == 1
    assert "IDP_GITHUB_APP_ID" in capsys.readouterr().out


def test_a_personal_token_is_refused(run, capsys, terminal, monkeypatch, key_file):
    monkeypatch.setenv("IDP_GITHUB_APP_ID", "12345")
    monkeypatch.setenv("IDP_GITHUB_APP_KEY", str(key_file))
    monkeypatch.setenv("IDP_GITHUB_TOKEN", "ghp_SECRET")
    assert run("--open-pr") == 1
    out = capsys.readouterr().out
    assert "refused" in out and "ghp_SECRET" not in out


def test_open_pr_waits_for_a_typed_yes(run, capsys, monkeypatch, key_file):
    monkeypatch.setenv("IDP_GITHUB_APP_ID", "12345")
    monkeypatch.setenv("IDP_GITHUB_APP_KEY", str(key_file))
    opened = []
    monkeypatch.setattr(cli.GitHubPullRequest, "open", lambda *a: opened.append(1) or "the address")
    monkeypatch.setattr("sys.stdin", io.StringIO("yes\n"))
    assert run("--open-pr") == 1 and opened == []  # piped, so nobody confirmed

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)

    def closed(prompt):
        raise EOFError
    for reply in (closed, lambda prompt: "", lambda prompt: "approved"):
        monkeypatch.setattr("builtins.input", reply)
        assert run("--open-pr") == 0 and opened == []
        assert "Nothing was opened" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert run("--open-pr") == 0 and opened == [1]


def test_another_team_on_the_command_line_is_refused(run, capsys):
    assert run("--team", "team-ops") == 1
    assert "not a member" in capsys.readouterr().out


def test_yes_does_not_open_a_prod_request(platform, run, capsys, terminal, monkeypatch, key_file):
    monkeypatch.setenv("IDP_GITHUB_APP_ID", "12345")
    monkeypatch.setenv("IDP_GITHUB_APP_KEY", str(key_file))
    monkeypatch.setattr(cli, "get_client", lambda: FakeModel(fields(environment="prod")))
    opened, asked = [], []
    monkeypatch.setattr(cli.GitHubPullRequest, "open", lambda *a: opened.append(1) or "the address")
    for reply, count in (("yes", 0), ("prod", 1)):
        monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or reply)
        assert cli.main(["a prod database called orders", "--platform-dir", str(platform.path),
                         "--open-pr"]) == 0
        assert len(opened) == count
    assert "Type prod" in asked[0]
