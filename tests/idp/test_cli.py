import pytest

from copilot import config
from copilot.idp import __main__ as cli
from copilot.idp import session

from conftest import FakeModel, fields


@pytest.fixture
def run(platform, tmp_path, monkeypatch):
    for name in ("IDP_GITHUB_TOKEN", "IDP_STATUS_URL", "IDP_STATUS_TOKEN"):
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


def test_open_pr_without_a_token_stops_early(run, capsys):
    assert run("--open-pr") == 1
    assert "not configured" in capsys.readouterr().out


def test_open_pr_waits_for_a_typed_yes(run, capsys, monkeypatch):
    monkeypatch.setenv("IDP_GITHUB_TOKEN", "t")
    monkeypatch.setattr(cli.GitHubPullRequest, "open", lambda *a: pytest.fail("opened"))

    def closed(prompt):
        raise EOFError
    for reply in (closed, lambda prompt: "", lambda prompt: "approved"):
        monkeypatch.setattr("builtins.input", reply)
        assert run("--open-pr") == 0
        assert "Nothing was opened" in capsys.readouterr().out


def test_another_team_on_the_command_line_is_refused(run, capsys):
    assert run("--team", "team-ops") == 1
    assert "not a member" in capsys.readouterr().out
