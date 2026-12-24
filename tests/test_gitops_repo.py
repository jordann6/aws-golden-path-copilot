"""The Terraform flow must never open a pull request on the platform repo."""
import pytest

from copilot import config, pipeline, reclaim, render


@pytest.mark.parametrize("repo", ["jordann6/idp-platform", "Jordann6/IDP-Platform", " jordann6/idp-platform/ ",
                                  "github.com/jordann6/idp-platform",
                                  "https://github.com/jordann6/idp-platform.git",
                                  "git@github.com:jordann6/idp-platform.git"])
def test_the_platform_repo_is_refused(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "GITOPS_REPO", repo)
    monkeypatch.setattr(config, "OUT_DIR", tmp_path)
    for module in (render, reclaim):
        monkeypatch.setattr(module, "_open_pr", lambda *a: pytest.fail("opened"))
        monkeypatch.setattr(module.shutil, "which", lambda name: None if name == "opa" else "/bin/gh")
    intent, team = pipeline.classify("a small postgres for staging, 20GB", "data-eng")
    with pytest.raises(ValueError, match="copilot.idp"):
        pipeline.run(intent, team, open_pr=True)
    with pytest.raises(ValueError, match="copilot.idp"):
        reclaim.render(reclaim.build(None, approval_label=True), open_pr=True)


def test_other_repos_and_dry_runs_still_work(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "OUT_DIR", tmp_path)
    intent, team = pipeline.classify("a small postgres for staging, 20GB", "data-eng")
    monkeypatch.setattr(config, "GITOPS_REPO", "jordann6/idp-platform")
    assert pipeline.run(intent, team)["outputs"]["pr_url"] is None
    monkeypatch.setattr(config, "GITOPS_REPO", "someone/idp-platform-gitops")
    config.check_gitops_repo()
