import pytest

from copilot.idp.outcome import Refused
from copilot.idp.session import from_github


def test_the_team_comes_from_the_catalog(platform):
    who = from_github(platform, login=lambda: "dev1")
    assert (who.team, who.user, who.cost_center) == ("team-data", "dev1", "cc-1001")
    assert from_github(platform, "team-ops", login=lambda: "dev2").team == "team-ops"


@pytest.mark.parametrize("login, team", [
    ("dev2", None), ("dev1", "team-ops"), ("dev1", "platform"), ("stranger", None), ("", None),
    ("stranger", "team-data"),
])
def test_everything_else_is_refused(platform, login, team):
    with pytest.raises(Refused) as e:
        from_github(platform, team, login=lambda: login)
    assert e.value.rule == "no-team"
