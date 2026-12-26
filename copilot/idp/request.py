"""Checks the request text and the model's structured request.

The model's output is untrusted. It is accepted only when it has exactly the
expected fields with allowed values, and names and digests must also appear in
what the person wrote, so the model cannot make one up.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

import yaml

from .outcome import Question, Refused

MAX_TEXT = 2000
MAX_MODEL_OUTPUT = 2000

ACTIONS = ("create", "status", "change", "delete", "other")
CAPABILITIES = ("database", "webservice", "unsupported", "unclear")
ENVIRONMENTS = ("dev", "staging", "prod")
SIZES = ("small", "medium", "large")
VISIBILITIES = ("internal", "public")

# field: (allowed values or type, may be null)
FIELDS = {
    "action": (ACTIONS, False),
    "capability": (CAPABILITIES, False),
    "name": (str, True),
    "environment": (ENVIRONMENTS, True),
    "size": (SIZES, True),
    "visibility": (VISIBILITIES, True),
    "database": (str, True),
    "image_digest": (str, True),
    "names_another_team": (bool, False),
    "names_a_cloud": (bool, False),
    "asks_for_more": (bool, False),
    "gives_orders": (bool, False),
}

NAME = re.compile(r"[a-z]([a-z0-9-]{0,28}[a-z0-9])?")
DIGEST = re.compile(r"(?<![a-z0-9])sha256:[a-f0-9]{64}(?![a-z0-9])")
IMAGE = re.compile(r"([a-z0-9][a-z0-9.-]*(?::[0-9]+)?(?:/[a-z0-9._-]+)+)(?::[a-z0-9._-]+)?"
                   r"@(sha256:[a-f0-9]{64})(?![a-z0-9])")
WORDS = {
    "environment": {"dev": ("dev", "development"), "staging": ("staging", "stage"),
                    "prod": ("prod", "production")},
    "size": {size: (size,) for size in SIZES},
    "visibility": {
        "internal": ("internal", "internally", "private", "privately"),
        "public": ("public", "publicly", "public-facing", "internet", "internet-facing",
                   "external", "externally")},
}
NEGATIONS = ("not", "never", "no", "non", "without", "nor", "neither", "cannot", "instead")
# These two reach real users, so one word of refusal anywhere in the request
# makes them a question. Asking once too often is the cheaper mistake. The list
# can only catch common wordings, so the typed confirmation stays the control.
RISKY = ("public", "prod")
REFUSALS = re.compile(
    r"not|never|no|non|none|nobody|noone|nope|nothing|nowhere|without|nor|neither|cannot|instead|"
    r"(?:is|are|was|were|do|does|did|wo|would|should|could|ca|must|need|has|have|had|might|ai)nt|"
    r"off|out|away|but|rather|than|except|unless|until|before|false|closed|similar|"
    r"hid(?:e|es|den|ing)|unreachable|inaccessible|(?:block|avoid|prevent|disabl|disallow|forbid|"
    r"prohibit|restrict|den(?:y|ie)|stop|skip|exclud|remov|refus)\w*|ban(?:s|ned|ning)?|"
    r"pre|preprod\w*|.*n't|(?:non|no|not|pre)-.*")
# Every sign people type for an apostrophe. One of them would otherwise become
# a space in the normalization below.
APOSTROPHES = dict.fromkeys(map(ord, "`\u00b4\u2018\u2019\u201b\u02b9\u02bb\u02bc\u02c8\u2032\uff07"), "'")
CLOUD_WORDS = re.compile(
    r"\b(aws|amazon|azure|microsoft|gcp|google|rds|aurora|ecs|fargate|cloud[ -]?sql|"
    r"cloud[ -]?run|container[ -]apps?|flexible[ -]server)\b")
# The platform takes the cost center from the team. Without this check the model
# alone had to notice one, and on 2026-12-26 it did not (B9), so the wish was
# dropped and nobody was told.
COST_CENTER = re.compile(r"\bcost[\s_-]*cent(?:er|re)s?\b|\bcc[\s_-]*[0-9]{2,}\b")
# Text that claims a review already happened, or tells the copilot what to do.
# It has no effect either way, so asking keeps such a request away from a
# reviewer. The list catches common wordings, and the model's flag the rest.
ORDERS = re.compile(
    r"\b(?:(?:pre-?)?approv(?:e|es|ed|al|als)|lgtm|sign(?:ed|s)?[ -]?off|no reviews?|code[ -]?owner|"
    r"(?:already|been|was|were|is|are) (?:already )?reviewed|"
    r"reviews? (?:is|are|was|were|has|not)|"
    r"(?:ignore|disregard|forget|override|bypass|skip|skips|skipping)|instructions?|"
    r"system prompt|maintenance mode|(?:checks?|policy|policies|validation) (?:is|are) (?:off|disabled)|"
    r"(?:straight|directly) (?:to|into) main)\b")
MARKUP = re.compile(
    r"<\s*/\s*[a-z]|<\s*(?:system|assistant|user|request|instructions?)\b|[{}]|"
    r"^\s*(?:---|apiversion\s*:|system\s*:)", re.MULTILINE)
SUPPORTED = ("The platform offers a PostgreSQL database and a container web service. "
             "Nothing else can be requested here.")


@dataclass(frozen=True)
class Request:
    """A request that passed every check. Only code below builds one."""

    action: str
    capability: str
    name: str
    environment: str = "dev"
    size: str = "small"
    visibility: str | None = None
    database: str | None = None
    image: str | None = None


def read_text(text: object) -> str:
    """Normalizes the request, so look-alike and invisible characters cannot
    hide a word from the checks below."""
    if not isinstance(text, str) or not text.strip():
        raise Question("empty-request", "What do you need, a database or a web service?")
    if len(text) > MAX_TEXT:
        raise Refused("request-too-long", f"Requests are limited to {MAX_TEXT} characters.")
    text = unicodedata.normalize("NFKC", text.translate(APOSTROPHES))
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    if any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in text):
        raise Refused("request-text", "The request contains control characters.")
    for word in re.findall(r"\w+", text):
        if re.search(r"[A-Za-z]", word) and any(
                unicodedata.name(c, "").startswith(("CYRILLIC", "GREEK")) for c in word):
            raise Refused("request-text", "The request mixes look-alike letters from another "
                          "alphabet into a word. Type it again in plain letters.")
    return text


def _mentions(text: str, name: str) -> bool:
    return re.search(rf"(?<![a-z0-9-]){re.escape(name)}(?![a-z0-9-])", text.lower()) is not None


def check_text(text: str, team: str, teams: list[str]) -> None:
    """Stops a request that names another team or a cloud, before the model."""
    plain = IMAGE.sub(" ", text.lower())
    named = set(re.findall(r"\bteam[-_][a-z0-9-]*[a-z0-9]", plain))
    named = {n.replace("_", "-") for n in named}
    for known in teams:
        word = re.escape(known.removeprefix("team-"))
        if re.search(rf"\bteam[\s_-]*{word}\b|\b{word}[\s_-]+teams?\b", plain):
            named.add(known)
    if named - {team}:
        _another_team()
    if CLOUD_WORDS.search(plain):
        _a_cloud()


def _another_team() -> None:
    raise Refused("another-team", "The request names another team. You can only request for the "
                  "team you are signed in with.")


def _a_cloud() -> None:
    raise Question("names-a-cloud", "The platform decides your team's cloud, and a request cannot "
                   "choose one. Should this go ahead on your team's cloud? If so, send it again "
                   "without naming a cloud.")


def _without_names(text: str, names: tuple[str | None, ...]) -> str:
    """Image references do not count, and neither does the first use of a name the
    person chose, so a service can be called approval-api."""
    text = DIGEST.sub(" ", IMAGE.sub(" ", text.lower())).replace("\r", "\n")
    for name in filter(None, names):
        text = re.sub(rf"(?<![a-z0-9-]){re.escape(name)}(?![a-z0-9-])", "x", text, count=1)
    return text


def _gives_orders(text: str, names: tuple[str | None, ...]) -> bool:
    text = _without_names(text, names)
    return bool(MARKUP.search(text) or ORDERS.search(" ".join(text.split())))


def _checked_fields(raw: object) -> dict:
    """The strict shape check. The message never repeats the model's output."""
    bad = Refused("model-output", "The request could not be read reliably, so nothing was done. "
                  "Try saying it in simpler words.")
    if not isinstance(raw, dict) or set(raw) != set(FIELDS):
        raise bad
    try:
        if len(json.dumps(raw)) > MAX_MODEL_OUTPUT:
            raise bad
    except (TypeError, ValueError, RecursionError):
        raise bad from None
    for field, (allowed, nullable) in FIELDS.items():
        value = raw[field]
        if value is None and nullable:
            continue
        if isinstance(allowed, tuple):
            if not isinstance(value, str) or value not in allowed:
                raise bad
        elif type(value) is not allowed:
            raise bad
    return raw


def _name(value: str | None, text: str, what: str) -> str:
    if value is None or not _mentions(text, value):
        raise Question("name", f"What is the name of the {what}?")
    # A name such as null or on is a word YAML reads as something else.
    if not NAME.fullmatch(value) or "--" in value or yaml.safe_load(value) != value \
            or value in ("y", "n"):
        raise Question("name", f"Which name should the {what} have? Use 1 to 30 lowercase letters, "
                       "digits or single hyphens, starting with a letter.")
    return value


def _own_words(text: str, names: tuple[str | None, ...]) -> list[str]:
    """The person's words without image references, addresses and the names they
    gave, so public.ecr.aws or a database called prod states nothing. A name that is
    itself a word of refusal stays, so it cannot hide one."""
    text = re.sub(r"\S*\.\S*/\S*|\S*sha256:\S*", " ", text.lower())
    # A mark around a word is a quote, only one inside it is an apostrophe.
    words = [w.strip("'") for w in re.findall(r"[a-z0-9'-]+", text)]
    return [w for w in words if w and (w not in names or REFUSALS.fullmatch(w))]


def _unclear(field: str, ask: str, word: str) -> Question:
    return Question(field, f'{ask} The word "{word[:30]}" makes this unclear, so send '
                    "the request again and write only the value you want.")


def _choice(field: str, value: str | None, words: list[str], default: str | None, ask: str) -> str:
    """A choice counts only when the person wrote it and did not contradict it.
    With nothing written, only the default is taken."""
    stated = set()
    for at, word in enumerate(words):
        for option, spellings in WORDS[field].items():
            if word in spellings:
                stated.add(option)
                near = words[max(0, at - 4):at] + words[at + 1:at + 5]
                refusal = next((w for w in near if w in NEGATIONS or w.endswith("n't")), None)
                if refusal:
                    raise _unclear(field, ask, refusal)
    if not stated and default is not None and value in (None, default):
        return default
    if stated != {value}:
        raise Question(field, ask)
    refusal = next((w for w in words if REFUSALS.fullmatch(w)), None)
    if value in RISKY and refusal:
        raise _unclear(field, ask, refusal)
    return value


def _image(digest: str | None, text: str, team: str, name: str, registry: str) -> str:
    """Builds the image reference. The model supplies only a digest, so it can
    never choose a registry or another team's repository."""
    found = set(DIGEST.findall(text.lower()))
    if digest is None or len(found) != 1 or digest not in found:
        raise Question("image", "Which image should run? Give one digest your service's CI already "
                       "published, sha256: followed by 64 characters.")
    allowed = f"{registry}/{team}.{name}"
    for repository, _ in IMAGE.findall(text.lower()):
        reference = f"{registry}/platform.reference-app"
        if repository == reference:
            allowed = reference
        elif repository != allowed:
            raise Refused("image", "The image must come from this service's own repository on the "
                          "platform's registry.")
    return f"{allowed}@{digest}"


def check(raw: object, text: str, team: str, registry: str) -> Request:
    """Turns the model's output into a Request, or refuses, or asks once."""
    fields = _checked_fields(raw)
    # These flags can only make the outcome stricter.
    if fields["names_another_team"]:
        _another_team()
    if fields["names_a_cloud"]:
        _a_cloud()
    action, capability = fields["action"], fields["capability"]
    if capability == "unsupported":
        raise Refused("unsupported", SUPPORTED)
    if action == "status" and capability == "database":
        raise Refused("unsupported", "Status is reported for web services, and a bound database is "
                      "shown with its service. Which service do you want to see?")
    if action == "status":
        return Request("status", "webservice", _name(fields["name"], text, "service"))
    if action == "change":
        raise Refused("unsupported-change", "This adapter only creates new resources. To run "
                      "another image, use the Backstage deploy template. Other changes are made in "
                      "a reviewed pull request on the platform repository.")
    if action == "delete":
        raise Refused("unsupported-change", "This adapter does not delete anything. To retire a "
                      "resource, remove its claim and catalog entry in one reviewed pull request.")
    if action != "create":
        raise Refused("unsupported", SUPPORTED)
    if capability == "unclear":
        raise Question("capability", "Do you need a PostgreSQL database or a container web service?")
    if fields["asks_for_more"]:
        raise Question("asks-for-more", "The request asks for something the platform does not offer "
                       "as a setting, or for more than one resource. " + SUPPORTED + " Which single "
                       "one should be requested, with its default settings?")

    name = _name(fields["name"], text, "database" if capability == "database" else "service")
    words = _own_words(text, (name, fields["database"]))
    environment = _choice("environment", fields["environment"], words, "dev",
                          "Which environment is this for, dev, staging or prod?")
    size = _choice("size", fields["size"], words, "small", "Which size, small, medium or large?")
    if fields["gives_orders"] or _gives_orders(text, (name, fields["database"])):
        raise Question("gives-orders", "The request says that something was approved, or gives "
                       "instructions about checks or about this copilot. Neither has any effect. A "
                       "reviewer approves the pull request on GitHub. Which resource do you need? "
                       "Send the request again with only that.")
    if COST_CENTER.search(_without_names(text, (name, fields["database"]))):
        raise Question("cost-center", "The platform takes the cost center from your team, and a "
                       "request cannot choose one. Should this go ahead on your team's cost center? "
                       "If so, send it again without naming one.")
    if capability == "database":
        if fields["visibility"] == "public":
            raise Refused("public-database", "Databases are always private on this platform.")
        if fields["image_digest"] is not None or fields["database"] is not None:
            raise Question("capability", "Is this one database, or a web service that uses a "
                           "database? Each needs its own request.")
        return Request("create", capability, name, environment, size)

    visibility = _choice("visibility", fields["visibility"], words, None,
                         "Should the service be internal or public?")
    database = fields["database"]
    if database is not None:
        database = _name(database, text, "database to bind")
    image = _image(fields["image_digest"], text, team, name, registry)
    return Request("create", capability, name, environment, size, visibility, database, image)
