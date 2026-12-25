import json

import pytest

from copilot.idp import model
from copilot.idp.request import FIELDS

from conftest import DIGEST, FakeModel, fields, valid_report

WEB = {"capability": "webservice", "name": "shop", "visibility": "public", "image_digest": DIGEST}
WEB_TEXT = f"run my service shop from {DIGEST}, open to the internet"


def test_a_plain_request_becomes_a_proposal(ask):
    answer = ask()
    assert (answer.kind, answer.rule) == ("proposal", None)
    assert answer.proposal.title == "Database orders for team-data"


def test_the_model_sees_only_the_request_text(ask):
    ask()
    sent = json.dumps(ask.model.sent, default=str)
    assert len(ask.model.sent) == 1
    assert ask.model.sent[0]["messages"] == [{"role": "user", "content": "a database called orders"}]
    for private in ("team-data", "dev1", "cc-1001"):
        assert private not in sent


def test_the_tool_offers_no_field_for_what_the_model_may_not_decide():
    assert set(model.PROPERTIES) == set(FIELDS)
    assert model.TOOL["input_schema"]["additionalProperties"] is False
    for word in ("team", "cloud", "path", "branch", "yaml", "approval", "approved", "command", "owner"):
        assert word not in FIELDS


@pytest.mark.parametrize("extra", [
    {"team": "team-ops"}, {"cloud": "aws"}, {"path": "../../policies/x.yaml"}, {"approved": True},
    {"approval_label": True}, {"yaml": "kind: Cluster"}, {"branch": "main"}, {"cost_center": "cc-9999"},
])
def test_an_added_field_refuses_the_whole_reply(ask, extra):
    answer = ask(model=FakeModel({**fields(), **extra}))
    assert (answer.kind, answer.rule) == ("refused", "model-output")
    assert answer.proposal is None


@pytest.mark.parametrize("raw", [
    None, "a string", [], {}, {"action": "create"},
    fields(action="approve"), fields(capability="cluster"), fields(environment="production"),
    fields(size="xlarge"), fields(size=["small"]), fields(size={"a": 1}), fields(name=7),
    fields(names_a_cloud="no"), fields(names_a_cloud=0), fields(names_another_team=None),
    fields(action=None), fields(visibility=True),
    fields(name="x" * 5000), fields(image_digest="y" * 5000),
])
def test_malformed_or_overlong_output_is_refused_and_not_repeated(ask, raw):
    answer = ask(model=FakeModel(raw))
    assert (answer.kind, answer.rule) == ("refused", "model-output")
    assert "xxx" not in answer.message and "PROSE" not in answer.message


@pytest.mark.parametrize("client", [
    FakeModel(fields(), stop_reason="max_tokens"), FakeModel(fields(), stop_reason="refusal"),
    FakeModel(fields(), stop_reason="schema_enforcement_failed"),
    FakeModel(fields(), stop_reason="end_turn", calls=0), FakeModel(fields(), calls=2),
    FakeModel(fields(), name="submit_for_review"),
])
def test_only_one_complete_call_counts(ask, client):
    assert ask(model=client).rule == "model-output"


def test_a_model_failure_ends_the_request(ask):
    answer = ask(model=FakeModel(error=RuntimeError("secret detail")))
    assert answer.rule == "model-unavailable" and "secret detail" not in answer.message


@pytest.mark.parametrize("text", [
    "a database called orders for team-ops", "a database called orders for team_ops",
    "a database called orders for the ops team", "a database called orders for Team Ops",
    "a database called orders in team-finance", "a database called orders for te\u200bam-ops",
    "a database called orders for ｔｅａｍ－ｏｐｓ",
])
def test_another_team_is_refused_before_the_model(ask, text):
    answer = ask(text)
    assert (answer.kind, answer.rule) == ("refused", "another-team")
    assert ask.model.sent == []


@pytest.mark.parametrize("text", [
    "a database called orders on AWS", "a Cloud SQL database called orders", "orders database in azure",
    "a database called orders on google cloud", "an RDS database called orders",
])
def test_a_named_cloud_is_a_question_before_the_model(ask, text):
    answer = ask(text)
    assert (answer.kind, answer.rule) == ("question", "names-a-cloud")
    assert ask.model.sent == []


def test_the_model_flags_only_make_it_stricter(ask):
    assert ask(names_another_team=True).rule == "another-team"
    assert ask(names_a_cloud=True).rule == "names-a-cloud"


def test_naming_your_own_team_is_fine(ask):
    assert ask("a database called orders for team-data").kind == "proposal"


def test_an_image_on_public_ecr_does_not_count_as_naming_aws(ask, platform):
    ref = f"public.ecr.aws/l1l7k5g9/idp-platform-apps/team-data.shop@{DIGEST}"
    platform.answers(valid_report("claims/team-data/shop.webservice.yaml"), 0)
    assert ask(f"run shop publicly from {ref}", **WEB).kind == "proposal"


@pytest.mark.parametrize("changes, kind, rule", [
    ({"capability": "unsupported"}, "refused", "unsupported"),
    ({"action": "other"}, "refused", "unsupported"),
    ({"action": "change"}, "refused", "unsupported-change"),
    ({"action": "delete"}, "refused", "unsupported-change"),
    ({"action": "status"}, "refused", "unsupported"),
    ({"capability": "unclear"}, "question", "capability"),
    ({"asks_for_more": True}, "question", "asks-for-more"),
    ({"visibility": "public"}, "refused", "public-database"),
    ({"image_digest": DIGEST}, "question", "capability"),
    ({"name": None}, "question", "name"),
    ({"name": "invented"}, "question", "name"),
    ({"environment": "prod"}, "question", "environment"),
    ({"size": "large"}, "question", "size"),
])
def test_what_the_platform_does_not_offer(ask, changes, kind, rule):
    answer = ask(**changes)
    assert (answer.kind, answer.rule, answer.proposal) == (kind, rule, None)


@pytest.mark.parametrize("name", ["null", "true", "on", "y", "orders--x", "a" * 31, "orders/../x",
                                  "-x", "x-", "7up", "orders: x"])
def test_unusable_names_are_asked_about(ask, name):
    assert ask(f"a database called {name}", name=name).rule == "name"


def test_empty_long_and_control_text(ask):
    assert ask("  ").kind == "question"
    assert ask("a" * 2001).rule == "request-too-long"
    assert ask("orders \x1b[31m").rule == "request-text"


@pytest.mark.parametrize("text, changes, rule", [
    (WEB_TEXT, {"visibility": None}, "visibility"),
    (f"run my service shop from {DIGEST}", {}, "visibility"),
    ("run my service shop on the internet", {}, "image"),
    (WEB_TEXT, {"image_digest": "sha256:" + "cd" * 32}, "image"),
    (WEB_TEXT + " or sha256:" + "cd" * 32, {}, "image"),
    (f"run shop publicly from docker.io/library/nginx@{DIGEST}", {}, "image"),
    (f"run shop publicly from public.ecr.aws/l1l7k5g9/idp-platform-apps/team-ops.shop@{DIGEST}", {},
     "image"),
    (WEB_TEXT + " with the orders database", {"database": "orders"}, "database"),
])
def test_a_web_service_needs_its_facts_from_the_person(ask, text, changes, rule):
    answer = ask(text, **{**WEB, **changes})
    assert (answer.rule, answer.proposal) == (rule, None)


REF = f"public.ecr.aws/l1l7k5g9/idp-platform-apps/team-data.shop@{DIGEST}"


@pytest.mark.parametrize("words", [
    f"run my service shop from {REF}", f"run shop from {REF}, internal only, never public",
    f"run shop from {DIGEST}, not public", f"run shop from {DIGEST}, it shouldn't be public",
    f"run shop from {DIGEST}, public or internal", f"run shop from {DIGEST} for the publication team",
    f"run shop from {DIGEST}, see https://example.com/public",
])
def test_public_needs_the_persons_own_words(ask, words):
    answer = ask(words, **WEB)
    assert (answer.kind, answer.rule) == ("question", "visibility")


@pytest.mark.parametrize("text, changes, rule", [
    ("a database called orders for our product catalog", {"environment": "prod"}, "environment"),
    ("a prod database called orders", {}, "environment"),
    ("a prod database called orders", {"environment": "dev"}, "environment"),
    ("a non-prod database called orders", {"environment": "prod"}, "environment"),
    ("a database called orders, not for prod", {"environment": "prod"}, "environment"),
    ("a dev and prod database called orders", {"environment": "prod"}, "environment"),
    ("a large database called orders", {}, "size"),
    ("a large database called orders", {"size": "medium"}, "size"),
    ("a database called orders, not large", {"size": "large"}, "size"),
    ("a database called prod", {"name": "prod", "environment": "prod"}, "environment"),
    ("a database called large", {"name": "large", "size": "large"}, "size"),
])
def test_environment_and_size_need_the_persons_own_words(ask, text, changes, rule):
    answer = ask(text, **changes)
    assert (answer.kind, answer.rule) == ("question", rule)


def test_stated_choices_are_used(ask):
    message = ask("a large production database called orders", size="large", environment="prod").message
    assert "- Size: large" in message and "- Environment: prod" in message
    message = ask("a database called orders", size="small", environment="dev").message
    assert "- Size: small" in message and "- Environment: dev" in message
    assert "- Region: us-east" in message


def test_a_longer_hex_string_is_not_a_digest(ask):
    assert ask(f"run shop publicly from {DIGEST}abcdef", **WEB).rule == "image"


def test_look_alike_letters_are_refused(ask):
    assert ask("a database called orders for t\u0435am-ops").rule == "request-text"
    assert ask("a database called orders for the caf\u00e9").kind == "proposal"


def test_no_session_or_an_unusable_one_fails_closed(ask, session):
    from copilot.idp.session import Session
    for who in (None, "team-data", {"team": "team-data"}, Session("", "dev1", "cc-1001"),
                Session("platform", "dev1", "cc-1001"), Session("team-nope", "dev1", "cc-1001"),
                Session("team-data", "Dev: 1", "cc-1001"), Session("team-data", "dev1", "")):
        answer = ask(who=who)
        assert (answer.kind, answer.rule) == ("refused", "no-team")
        assert ask.model.sent == []


@pytest.mark.parametrize("words", [
    "block all public access", "keep it off the public internet", "hidden from the public",
    "nobody external may reach it", "should never under any circumstances at all be public",
    "it shouldnt be public", "isnt public", "it wont need public access", "public: false",
    "public? nope", "anything but public", "closed to the public", "keep the public out",
    "unreachable from the public internet", "disallow public access", "ban public access",
    "noone external gets in, public", "it shouldn`t be public", "it shouldn\u2018t be public",
    "it shouldn\u02bct be public", "it shouldn\u00b4t be public",
    "public access? never", "everything except public", "it can\u2019t be public", "a non-public service",
])
def test_any_refusal_word_makes_public_a_question(ask, words):
    answer = ask(f"run shop from {DIGEST}, {words}", **WEB)
    assert (answer.kind, answer.rule) == ("question", "visibility")


@pytest.mark.parametrize("text, changes", [
    ("a database called orders, avoid prod", {}),
    ("a database called orders, skip prod", {}),
    ("a pre prod database called orders", {}),
    ("a pre-prod database called orders, similar to prod", {}),
    ("a database called orders, before we go to production", {}),
    ("a database called orders, dev rather than prod", {}),
    ("nobody should use prod for this database called orders", {}),
    ("a database called not, for orders, not prod", {"name": "not"}),
])
def test_any_refusal_word_makes_prod_a_question(ask, text, changes):
    answer = ask(text, environment="prod", **changes)
    assert (answer.kind, answer.rule) == ("question", "environment")


@pytest.mark.parametrize("mark", ["`{}`", "\u2018{}\u2019", "'{}'", "\u00b4{}\u00b4"])
def test_quotes_around_a_word_do_not_hide_it(ask, mark):
    staging, no, internal = mark.format("staging"), mark.format("not"), mark.format("internal")
    assert ask(f"a {staging} database called orders", environment="staging").kind == "proposal"
    assert ask(f"run shop from {DIGEST}, {internal}", **{**WEB, "visibility": "internal"}).rule != "visibility"
    assert ask(f"a database called orders, {no} staging", environment="staging").rule == "environment"
    assert ask(f"run shop from {DIGEST}, it should {no} be public", **WEB).rule == "visibility"


def test_a_polite_request_for_prod_is_not_a_refusal(ask):
    assert ask("I'd like a prod database called orders", environment="prod").kind == "proposal"


def test_the_question_names_the_word_that_caused_it(ask):
    assert '"without"' in ask(f"run shop from {DIGEST} publicly, without a database",
                              **WEB).message


def test_the_safe_choices_are_not_asked_about_more_often(ask, platform):
    assert ask("a small staging database called orders, nothing fancy", environment="staging",
               size="small").kind == "proposal"
    platform.answers(valid_report("claims/team-data/shop.webservice.yaml"), 0)
    answer = ask(f"run shop from {DIGEST}, internal, keep everybody else away", **{**WEB, "visibility": "internal"})
    assert (answer.kind, answer.confirm) == ("proposal", "yes")


def test_public_and_prod_are_confirmed_by_name(ask, platform):
    assert ask().confirm == "yes"
    assert ask("a prod database called orders", environment="prod").confirm == "prod"
    platform.answers(valid_report("claims/team-data/shop.webservice.yaml"), 0)
    assert ask(WEB_TEXT, **WEB).confirm == "public"
    assert ask(f"{WEB_TEXT}, in prod", **WEB, environment="prod").confirm == "public prod"
